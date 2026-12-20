"""Applies the numbered SQL migrations in `storage/migrations/` (docs/DATABASE.md §2).

- Each migration runs in one transaction and is recorded in
  `schema_migrations` with a checksum.
- A changed checksum on an applied migration stops start-up: migrations are
  never edited after they ship; fix forward with a new one.
- Before migrating a database that already holds data, the file is copied to
  `<name>.bak-<version>` so the user can roll back.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

_FILE_RE = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")

_LEDGER = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY,
    name        TEXT    NOT NULL,
    checksum    TEXT    NOT NULL,
    applied_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
"""


class MigrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str

    @property
    def checksum(self) -> str:
        # Line endings are normalized so a Git checkout with CRLF does not change it.
        return hashlib.sha256(self.sql.replace("\r\n", "\n").encode()).hexdigest()


def available_migrations() -> list[Migration]:
    found = []
    for entry in resources.files("vectorscout.storage.migrations").iterdir():
        m = _FILE_RE.match(entry.name)
        if m:
            found.append(Migration(int(m.group(1)), m.group(2), entry.read_text(encoding="utf-8")))
    found.sort(key=lambda mig: mig.version)
    versions = [mig.version for mig in found]
    if versions != list(range(1, len(found) + 1)):
        raise MigrationError(f"Migrations must be numbered 0001, 0002... without gaps; found {versions}")
    return found


def _has_user_data(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
        "AND name <> 'schema_migrations' LIMIT 1"
    ).fetchone()
    return row is not None


def _backup(conn: sqlite3.Connection, db_path: Path | str, version: int) -> Path | None:
    if str(db_path) == ":memory:":
        return None
    target = Path(f"{db_path}.bak-{version:04d}")
    dest = sqlite3.connect(target)
    try:
        conn.backup(dest)
    finally:
        dest.close()
    return target


def migrate(
    conn: sqlite3.Connection,
    db_path: Path | str = ":memory:",
    migrations: list[Migration] | None = None,
) -> list[int]:
    """Apply pending migrations. Returns the versions applied."""
    migrations = available_migrations() if migrations is None else migrations
    has_ledger = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
    ).fetchone() is not None
    applied = {row[0]: row[1] for row in conn.execute("SELECT version, checksum FROM schema_migrations")} \
        if has_ledger else {}

    for mig in migrations:
        if mig.version in applied and applied[mig.version] != mig.checksum:
            raise MigrationError(
                f"Migration {mig.version:04d}_{mig.name} was changed after it was applied. "
                "Migrations must not be edited; add a new one instead."
            )

    pending = [mig for mig in migrations if mig.version not in applied]
    if not pending:
        return []
    if _has_user_data(conn):
        _backup(conn, db_path, pending[0].version)  # an exact copy, before anything changes
    conn.executescript(_LEDGER)

    done = []
    for mig in pending:
        script = (
            "BEGIN IMMEDIATE;\n"
            f"{mig.sql}\n;\n"
            f"INSERT INTO schema_migrations (version, name, checksum) "
            f"VALUES ({mig.version}, '{mig.name}', '{mig.checksum}');\n"
            f"PRAGMA user_version = {mig.version};\n"
            "COMMIT;"
        )
        try:
            conn.executescript(script)
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise MigrationError(f"Migration {mig.version:04d}_{mig.name} failed: {exc}") from exc
        done.append(mig.version)
    return done

"""The SQLite database: one file, opened lazily, migrated on first use.

Settings follow docs/DATABASE.md §1. Every connection loads sqlite-vec (vector
search, Phase 2); connections run in autocommit mode;
every logical change is wrapped in `transaction()`, which takes the write
lock up front (`BEGIN IMMEDIATE`) so two open shells never deadlock.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA foreign_keys=ON",
    "PRAGMA busy_timeout=5000",
    "PRAGMA synchronous=NORMAL",
)


class ExtensionError(RuntimeError):
    """sqlite-vec could not be loaded into this Python's SQLite."""


def load_vector_extension(conn: sqlite3.Connection) -> None:
    import sqlite_vec

    try:
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
    except (AttributeError, sqlite3.Error) as exc:
        raise ExtensionError(
            f"sqlite-vec could not be loaded ({exc}). This Python's SQLite does not allow extensions; "
            "use a python.org or uv-managed Python."
        ) from exc
    finally:
        with suppress(AttributeError, sqlite3.Error):
            conn.enable_load_extension(False)


def connect(path: Path | str, *, vectors: bool = True) -> sqlite3.Connection:
    """Open a connection with the project's settings (no migrations)."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    for pragma in PRAGMAS:
        conn.execute(pragma)
    if vectors:
        try:
            load_vector_extension(conn)
        except BaseException:
            conn.close()
            raise
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """All-or-nothing block. Nested use joins the outer transaction."""
    if conn.in_transaction:
        yield conn
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone()
    return row is not None


class Database:
    """Lazily opened, migrated database. `conn` opens it on first use."""

    def __init__(self, path: Path | str) -> None:
        self.path = path
        self._conn: sqlite3.Connection | None = None

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            from vectorscout.storage.migrate import migrate

            conn = connect(self.path)
            try:
                migrate(conn, self.path)
            except BaseException:
                conn.close()
                raise
            self._conn = conn
        return self._conn

    @property
    def is_open(self) -> bool:
        return self._conn is not None

    def transaction(self):
        return transaction(self.conn)

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

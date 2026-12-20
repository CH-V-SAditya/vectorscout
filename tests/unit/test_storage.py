"""Phase 1: database connection and migrations (docs/DATABASE.md §1–2)."""

from __future__ import annotations

import sqlite3

import pytest

from vectorscout.storage.db import Database, connect, transaction
from vectorscout.storage.migrate import Migration, MigrationError, available_migrations, migrate

CORE_TABLES = {"app_state", "paths", "path_merges", "sessions", "session_merges", "session_paths",
               "session_entries", "entry_steps", "usage_log", "schema_migrations"}


def tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_fresh_database_gets_core_schema_and_pragmas(tmp_path):
    db = Database(tmp_path / "v.db")
    conn = db.conn
    assert tables(conn) >= CORE_TABLES
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(available_migrations())
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    assert not list(tmp_path.glob("*.bak-*")), "an empty database needs no backup"
    db.close()


def test_migrations_are_numbered_without_gaps():
    versions = [m.version for m in available_migrations()]
    assert versions == list(range(1, len(versions) + 1))


def test_migrating_twice_does_nothing(tmp_path):
    conn = connect(tmp_path / "v.db")
    assert migrate(conn, tmp_path / "v.db") == [m.version for m in available_migrations()]
    assert migrate(conn, tmp_path / "v.db") == []
    conn.close()


def test_phase0_database_is_adopted_with_backup(tmp_path):
    """A Phase 0 file holds only usage_log; 0001 adopts it and keeps its rows."""
    path = tmp_path / "v.db"
    old = sqlite3.connect(path)
    old.executescript(
        "CREATE TABLE usage_log (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL DEFAULT 'x', session_id INTEGER, "
        "command TEXT NOT NULL, status TEXT NOT NULL, model TEXT, input_tokens INTEGER NOT NULL DEFAULT 0, "
        "output_tokens INTEGER NOT NULL DEFAULT 0, cache_read_tokens INTEGER NOT NULL DEFAULT 0, "
        "latency_ms INTEGER NOT NULL DEFAULT 0);"
        "INSERT INTO usage_log (command, status) VALUES ('help', 'ok');"
    )
    old.commit()
    old.close()
    db = Database(path)
    assert db.conn.execute("SELECT command FROM usage_log").fetchone()[0] == "help"
    backup = tmp_path / "v.db.bak-0001"
    assert backup.exists()
    with sqlite3.connect(backup) as copy:
        assert tables(copy) == {"usage_log"}
    db.close()


def test_edited_migration_stops_startup(tmp_path):
    conn = connect(tmp_path / "v.db")
    migrate(conn)
    real = available_migrations()
    edited = [Migration(real[0].version, real[0].name, real[0].sql + "\n-- edited")]
    with pytest.raises(MigrationError, match="changed after it was applied"):
        migrate(conn, migrations=edited)
    conn.close()


def test_checksum_ignores_line_endings():
    mig = available_migrations()[0]
    assert Migration(1, mig.name, mig.sql.replace("\n", "\r\n")).checksum == mig.checksum


def test_failed_migration_rolls_back(tmp_path):
    conn = connect(tmp_path / "v.db")
    migrate(conn)
    real = available_migrations()
    n = len(real) + 1
    broken = [*real, Migration(n, "broken", "CREATE TABLE half (x);\nSELECT * FROM missing;")]
    with pytest.raises(MigrationError, match=f"{n:04d}_broken failed"):
        migrate(conn, migrations=broken)
    assert "half" not in tables(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(real)
    assert not conn.in_transaction
    conn.close()


def test_transaction_is_all_or_nothing(tmp_path):
    db = Database(tmp_path / "v.db")
    with pytest.raises(RuntimeError), db.transaction():
        db.conn.execute("INSERT INTO paths (name) VALUES ('kept?')")
        raise RuntimeError("boom")
    assert db.conn.execute("SELECT COUNT(*) FROM paths").fetchone()[0] == 0
    with transaction(db.conn), transaction(db.conn):  # nested joins the outer one
        db.conn.execute("INSERT INTO paths (name) VALUES ('kept')")
    assert db.conn.execute("SELECT COUNT(*) FROM paths").fetchone()[0] == 1
    db.close()


def test_schema_enforces_its_rules(tmp_path):
    conn = Database(tmp_path / "v.db").conn
    conn.execute("INSERT INTO paths (name) VALUES ('RAG')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO paths (name) VALUES ('rag')")  # unique among active, case-insensitive
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE paths SET status = 'archived'")  # archived needs archived_at
    conn.execute("INSERT INTO sessions (name) VALUES ('s')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE sessions SET last_output_json = 'not json'")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO session_entries (session_id, seq, kind, typed_text, status) "
                     "VALUES (99, 1, 'command', 'x', 'ok')")  # foreign keys are on
    conn.close()


def test_phase1_database_upgrades_to_documents_with_backup(tmp_path):
    """A database at 0001 with a path gains the Phase 2 tables; the path survives; a backup is kept."""
    path = tmp_path / "v.db"
    conn = connect(path)
    migrate(conn, path, migrations=available_migrations()[:1])
    conn.execute("INSERT INTO paths (name) VALUES ('rag')")
    assert migrate(conn, path) == [m.version for m in available_migrations()[1:]]
    assert {"documents", "chunks", "chunk_vectors", "sources", "host_limits", "searches"} <= tables(conn)
    assert conn.execute("SELECT name FROM paths").fetchone()[0] == "rag"
    with sqlite3.connect(path.with_name("v.db.bak-0002")) as copy:
        assert "documents" not in tables(copy)
    conn.close()

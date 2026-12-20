"""`app_state`: shell state that survives restarts (docs/DATABASE.md §4.1)."""

from __future__ import annotations

import sqlite3

ACTIVE_PATH = "active_path_id"
ACTIVE_SESSION = "active_session_id"


def get(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def get_int(conn: sqlite3.Connection, key: str) -> int | None:
    value = get(conn, key)
    return int(value) if value is not None and value.isdigit() else None


def put(conn: sqlite3.Connection, key: str, value: str | int | None) -> None:
    if value is None:
        conn.execute("DELETE FROM app_state WHERE key = ?", (key,))
    else:
        conn.execute(
            "INSERT INTO app_state (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )

"""PDFs made by `doc` (docs/DATABASE.md §11, migration 0009)."""

from __future__ import annotations

import sqlite3

FORMATS = ("study_notes", "journal", "outputs")


def record(conn: sqlite3.Connection, *, title: str, file_path: str, scope: str, format: str,
           session_id: int | None) -> int:
    cur = conn.execute(
        "INSERT INTO generated_docs (title, file_path, scope, format, session_id) VALUES (?, ?, ?, ?, ?)",
        (title, file_path, scope, format, session_id),
    )
    return cur.lastrowid


def count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM generated_docs").fetchone()[0]

"""`usage_log`: one row per executed step or internal AI call (docs/DATABASE.md §4.5)."""

from __future__ import annotations

import sqlite3


def record(
    conn: sqlite3.Connection,
    *,
    command: str,
    status: str,
    latency_ms: int,
    model: str | None = None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    session_id: int | None = None,
) -> None:
    conn.execute(
        "INSERT INTO usage_log (session_id, command, status, model, input_tokens, output_tokens, "
        "cache_read_tokens, latency_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (session_id, command, status, model, input_tokens, output_tokens, cache_read_tokens, latency_ms),
    )


def rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(conn.execute("SELECT * FROM usage_log ORDER BY id"))

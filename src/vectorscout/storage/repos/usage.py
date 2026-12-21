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


SEARCH_MODEL = "tavily-basic"  # one row per Tavily search (one credit); no tokens (= tavily.SEARCH_MODEL)


def tokens_since(conn: sqlite3.Connection, since: str) -> int:
    """Model input + output tokens logged since `since` (UTC, the table's timestamp format)."""
    row = conn.execute("SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM usage_log "
                       "WHERE created_at >= ? AND model IS NOT NULL AND model != ?", (since, SEARCH_MODEL)).fetchone()
    return int(row[0])


def searches_since(conn: sqlite3.Connection, since: str) -> int:
    row = conn.execute("SELECT count(*) FROM usage_log WHERE created_at >= ? AND model = ? AND status = 'ok'",
                       (since, SEARCH_MODEL)).fetchone()
    return int(row[0])


def totals_since(conn: sqlite3.Connection, since: str) -> list[tuple]:
    """(command, status, model, rows, input, output, cache read, latency ms total) since `since`, per group."""
    return list(conn.execute(
        "SELECT command, status, model, count(*), SUM(input_tokens), SUM(output_tokens), SUM(cache_read_tokens), "
        "SUM(latency_ms) FROM usage_log WHERE created_at >= ? GROUP BY command, status, model "
        "ORDER BY command, status, model", (since,)))

"""Fetch pipeline state: `host_limits`, `fetch_log` and `sources` (docs/DATABASE.md §5).

The rate limiter's slot reservation is atomic across shells and processes:
it runs inside `BEGIN IMMEDIATE`, which takes SQLite's write lock first.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from vectorscout.storage.db import transaction

STALE_IN_FLIGHT_MS = 60_000  # a request "in flight" longer than this belongs to a crashed process
MAX_BACKOFF_MS = 6 * 3600 * 1000


@dataclass(frozen=True)
class Slot:
    """Result of one reservation attempt: granted, or how long to wait."""

    granted: bool
    wait_ms: int = 0
    backoff: bool = False  # the wait comes from a 429/503 backoff, not the normal gap


def ensure_host(conn: sqlite3.Connection, host: str, min_interval_ms: int) -> None:
    """Create the host's row, or raise its interval to at least `min_interval_ms`'s configured value."""
    conn.execute(
        "INSERT INTO host_limits (host, min_interval_ms) VALUES (?, ?) "
        "ON CONFLICT(host) DO UPDATE SET min_interval_ms = excluded.min_interval_ms",
        (host, min_interval_ms),
    )


def reserve(conn: sqlite3.Connection, host: str, now_ms: int, default_interval_ms: int = 1000) -> Slot:
    with transaction(conn):
        row = conn.execute(
            "SELECT min_interval_ms, next_allowed_ms, in_flight, in_flight_since, backoff_until_ms, crawl_delay_ms "
            "FROM host_limits WHERE host = ?", (host,)).fetchone()
        if row is None:
            conn.execute("INSERT INTO host_limits (host, min_interval_ms) VALUES (?, ?)", (host, default_interval_ms))
            row = (default_interval_ms, 0, 0, None, 0, None)
        interval, next_allowed, in_flight, since, backoff_until, crawl = row
        if in_flight and since is not None and now_ms - since > STALE_IN_FLIGHT_MS:
            in_flight = 0
        if now_ms < backoff_until:
            return Slot(False, backoff_until - now_ms, backoff=True)
        if in_flight:
            return Slot(False, max(50, min(interval, 500)))
        if now_ms < next_allowed:
            return Slot(False, next_allowed - now_ms)
        gap = max(interval, crawl or 0)
        conn.execute("UPDATE host_limits SET in_flight = 1, in_flight_since = ?, next_allowed_ms = ? WHERE host = ?",
                     (now_ms, now_ms + gap, host))
    return Slot(True)


def release(conn: sqlite3.Connection, host: str, now_ms: int) -> None:
    """End the request. The next one may start one full interval after this one ended."""
    with transaction(conn):
        conn.execute(
            "UPDATE host_limits SET in_flight = 0, in_flight_since = NULL, "
            "next_allowed_ms = max(next_allowed_ms, ? + max(min_interval_ms, coalesce(crawl_delay_ms, 0))) "
            "WHERE host = ?", (now_ms, host))


def backoff(conn: sqlite3.Connection, host: str, now_ms: int, retry_after_ms: int | None, jitter_ms: int) -> int:
    """Record a 429/503. Returns the wait in ms before this host may be asked again."""
    with transaction(conn):
        conn.execute("INSERT OR IGNORE INTO host_limits (host, min_interval_ms) VALUES (?, 1000)", (host,))
        level = conn.execute("SELECT backoff_level FROM host_limits WHERE host = ?", (host,)).fetchone()[0] + 1
        wait = retry_after_ms if retry_after_ms is not None else 60_000 * 2 ** (level - 1) + jitter_ms
        wait = min(max(wait, 0), MAX_BACKOFF_MS)
        conn.execute("UPDATE host_limits SET backoff_level = ?, backoff_until_ms = ? WHERE host = ?",
                     (level, now_ms + wait, host))
    return wait


def clear_backoff(conn: sqlite3.Connection, host: str) -> None:
    conn.execute("UPDATE host_limits SET backoff_level = 0 WHERE host = ? AND backoff_level > 0", (host,))


def host_row(conn: sqlite3.Connection, host: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM host_limits WHERE host = ?", (host,)).fetchone()


# -- fetch_log -------------------------------------------------------------------


def log_fetch(conn: sqlite3.Connection, *, host: str, url: str, status: int | None, error: str | None,
              size: int, not_modified: bool, duration_ms: int) -> None:
    conn.execute(
        "INSERT INTO fetch_log (host, url, status, error, bytes, not_modified, duration_ms) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (host, url, status, error, size, int(not_modified), duration_ms),
    )


def prune_fetch_log(conn: sqlite3.Connection, days: int = 30) -> int:
    cur = conn.execute("DELETE FROM fetch_log WHERE started_at < strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?)",
                       (f"-{int(days)} days",))
    return cur.rowcount


def fetch_log(conn: sqlite3.Connection, host: str | None = None) -> list[sqlite3.Row]:
    if host is None:
        return list(conn.execute("SELECT * FROM fetch_log ORDER BY id"))
    return list(conn.execute("SELECT * FROM fetch_log WHERE host = ? ORDER BY id", (host,)))


# -- sources ---------------------------------------------------------------------


@dataclass(frozen=True)
class SourceRow:
    id: int
    name: str
    kind: str
    url: str
    host: str
    poll_interval_s: int
    etag: str | None
    last_modified: str | None
    failure_count: int


def _source(row: sqlite3.Row) -> SourceRow:
    return SourceRow(row["id"], row["name"], row["kind"], row["url"], row["host"], row["poll_interval_s"],
                     row["etag"], row["last_modified"], row["failure_count"])


def due_sources(conn: sqlite3.Connection, now_iso: str, kinds: set[str] | None = None) -> list[SourceRow]:
    rows = conn.execute("SELECT * FROM sources WHERE state = 'active' AND next_poll_at <= ? ORDER BY next_poll_at, id",
                        (now_iso,))
    out = [_source(r) for r in rows]
    return [s for s in out if kinds is None or s.kind in kinds]


def all_sources(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(conn.execute("SELECT * FROM sources ORDER BY id"))


def record_poll(conn: sqlite3.Connection, source_id: int, *, status: int | None, next_poll_at: str,
                etag: str | None, last_modified: str | None, failed: bool, pause_after: int = 5) -> None:
    with transaction(conn):
        conn.execute(
            "UPDATE sources SET last_status = ?, last_polled_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), "
            "next_poll_at = ?, etag = coalesce(?, etag), last_modified = coalesce(?, last_modified), "
            "failure_count = CASE WHEN ? THEN failure_count + 1 ELSE 0 END WHERE id = ?",
            (status, next_poll_at, etag, last_modified, int(failed), source_id),
        )
        conn.execute("UPDATE sources SET state = 'paused' WHERE id = ? AND failure_count >= ?",
                     (source_id, pause_after))

"""Per-host rate limits persisted in SQLite (PLAN.md §4.3, docs/DATABASE.md §5.2).

Every request first reserves a slot for its host's limit key. The reservation
is a `BEGIN IMMEDIATE` transaction, so two shells, or two processes, can never
start requests to the same host closer together than its interval, and never
have two in flight at once (one connection per host).

Each thread uses its own SQLite connection, so independent hosts can be
fetched in parallel.
"""

from __future__ import annotations

import random
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from vectorscout.storage.db import connect
from vectorscout.storage.repos import fetch_state


class RateLimited(Exception):
    """The host cannot be asked within the time the caller is willing to wait."""

    def __init__(self, host: str, wait_ms: int, backoff: bool) -> None:
        self.host, self.wait_ms, self.backoff = host, wait_ms, backoff
        reason = "asked us to slow down" if backoff else "is busy"
        super().__init__(f"{host} {reason}; next request allowed in {_human(wait_ms)}")


def _human(ms: int) -> str:
    s = max(1, round(ms / 1000))
    if s < 90:
        return f"{s} s"
    if s < 5400:
        return f"{round(s / 60)} min"
    return f"{round(s / 3600, 1)} h"


def _now_ms() -> int:
    return int(time.time() * 1000)


class HostLimiter:
    def __init__(
        self,
        db_path: Path | str,
        *,
        clock_ms: Callable[[], int] = _now_ms,
        sleep: Callable[[float], None] = time.sleep,
        jitter_ms: Callable[[], int] = lambda: random.randint(0, 15_000),
        intervals: dict[str, int] | None = None,
        default_interval_ms: int = 1000,
    ) -> None:
        self.db_path = db_path
        self.clock_ms = clock_ms
        self.sleep = sleep
        self.jitter_ms = jitter_ms
        self.default_interval_ms = default_interval_ms
        self._local = threading.local()
        self._lock = threading.Lock()
        self._conns: list[sqlite3.Connection] = []
        self._intervals = dict(intervals or {})
        self._applied: set[str] = set()

    @property
    def conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = connect(self.db_path, vectors=False)
            self._local.conn = conn
            with self._lock:
                self._conns.append(conn)
        return conn

    def close(self) -> None:
        with self._lock:
            for conn in self._conns:
                conn.close()
            self._conns = []
        self._local = threading.local()

    def _apply_interval(self, host: str) -> None:
        if host in self._intervals and host not in self._applied:
            fetch_state.ensure_host(self.conn, host, self._intervals[host])
            self._applied.add(host)

    @contextmanager
    def slot(self, host: str, *, max_wait_ms: int = 15_000) -> Iterator[None]:
        """Wait for and hold the host's slot for one request."""
        self._apply_interval(host)
        waited = 0
        while True:
            got = fetch_state.reserve(self.conn, host, self.clock_ms(), self.default_interval_ms)
            if got.granted:
                break
            if got.backoff or waited + got.wait_ms > max_wait_ms:
                raise RateLimited(host, got.wait_ms, got.backoff)
            self.sleep(got.wait_ms / 1000)
            waited += got.wait_ms
        try:
            yield
        finally:
            fetch_state.release(self.conn, host, self.clock_ms())

    def backoff(self, host: str, retry_after_s: float | None) -> int:
        """Record a 429/503; returns the wait in ms."""
        retry_ms = None if retry_after_s is None else int(retry_after_s * 1000)
        return fetch_state.backoff(self.conn, host, self.clock_ms(), retry_ms, self.jitter_ms())

    def succeeded(self, host: str) -> None:
        fetch_state.clear_backoff(self.conn, host)

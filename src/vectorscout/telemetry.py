"""Usage log: tokens and latency per executed step (docs/DATABASE.md §4.5).

Since Phase 1 the table lives in the shared database (migration 0001); the
SQL is in `storage/repos/usage.py`.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from vectorscout.storage.db import Database
from vectorscout.storage.repos import usage


class UsageLog:
    def __init__(self, db: Database | Path) -> None:
        self.db = db if isinstance(db, Database) else Database(db)

    def record(
        self,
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
        usage.record(self.db.conn, command=command, status=status, latency_ms=latency_ms, model=model,
                     input_tokens=input_tokens, output_tokens=output_tokens,
                     cache_read_tokens=cache_read_tokens, session_id=session_id)

    def rows(self) -> list[sqlite3.Row]:
        return usage.rows(self.db.conn)

    def close(self) -> None:
        self.db.close()

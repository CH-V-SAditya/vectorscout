"""Phase 8: `teach_runs` (docs/DATABASE.md §11)."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

_NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"


@dataclass(frozen=True)
class Lesson:
    kind: str  # 'intro' | 'foundation' | 'main'
    concept_id: str
    skipped: bool = False


@dataclass(frozen=True)
class TeachRun:
    id: int
    path_id: int | None
    concept_id: str
    plan: list[Lesson]
    current_index: int  # the lesson shown last
    status: str


def _row(r) -> TeachRun:
    plan = [Lesson(x["kind"], x["concept_id"], x.get("skipped", False)) for x in json.loads(r[3])]
    return TeachRun(r[0], r[1], r[2], plan, r[4], r[5])


_COLUMNS = "id, path_id, concept_id, plan_json, current_index, status"


def _plan_json(plan: list[Lesson]) -> str:
    return json.dumps([{"kind": x.kind, "concept_id": x.concept_id, "skipped": x.skipped} for x in plan])


def create_run(conn: sqlite3.Connection, path_id: int | None, concept_id: str, plan: list[Lesson]) -> TeachRun:
    plan_json = _plan_json(plan)
    cur = conn.execute("INSERT INTO teach_runs (path_id, concept_id, plan_json) VALUES (?, ?, ?)",
                       (path_id, concept_id, plan_json))
    return TeachRun(cur.lastrowid, path_id, concept_id, plan, 0, "in_progress")


def active_run(conn: sqlite3.Connection, path_id: int | None, concept_id: str | None = None) -> TeachRun | None:
    """The most recent unfinished run in this path (for one concept, or any)."""
    sql = f"SELECT {_COLUMNS} FROM teach_runs WHERE path_id IS ? AND status = 'in_progress'"
    params: list = [path_id]
    if concept_id is not None:
        sql += " AND concept_id = ?"
        params.append(concept_id)
    r = conn.execute(sql + " ORDER BY updated_at DESC, id DESC LIMIT 1", params).fetchone()
    return _row(r) if r else None


def with_skipped(run: TeachRun, index: int) -> TeachRun:
    """The run with one more lesson marked skipped (not saved yet: see save_progress)."""
    plan = [Lesson(x.kind, x.concept_id, x.skipped or i == index) for i, x in enumerate(run.plan)]
    return TeachRun(run.id, run.path_id, run.concept_id, plan, run.current_index, run.status)


def save_progress(conn: sqlite3.Connection, run: TeachRun, index: int, status: str = "in_progress") -> None:
    """The lesson now shown, the plan (with skips) and the status, in one statement."""
    conn.execute(f"UPDATE teach_runs SET current_index = ?, plan_json = ?, status = ?, updated_at = {_NOW} "
                 "WHERE id = ?", (index, _plan_json(run.plan), status, run.id))


def set_status(conn: sqlite3.Connection, run_id: int, status: str) -> None:
    conn.execute(f"UPDATE teach_runs SET status = ?, updated_at = {_NOW} WHERE id = ?", (status, run_id))

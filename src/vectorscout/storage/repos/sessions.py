"""Sessions, their path links, entries and steps (docs/DATABASE.md §4.3–4.4)."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any

from vectorscout.storage.db import transaction
from vectorscout.storage.repos.paths import NOW, NameTaken

ENTRY_STATUSES = ("ok", "partial", "failed", "cancelled")
STEP_STATUSES = ("ok", "failed", "skipped", "withheld")


@dataclass(frozen=True)
class SessionRow:
    id: int
    name: str
    status: str
    created_at: str
    last_active_at: str
    archived_at: str | None
    merged_into: int | None

    @property
    def archived(self) -> bool:
        return self.status == "archived"


@dataclass(frozen=True)
class SessionSummary:
    session: SessionRow
    entries: int
    paths: list[str]


@dataclass(frozen=True)
class EntryRow:
    id: int
    session_id: int
    seq: int
    kind: str
    typed_text: str
    line_text: str | None
    path_id: int | None
    path_name: str | None
    status: str
    pinned: bool
    original_ref: str | None
    created_at: str


@dataclass(frozen=True)
class StepRow:
    entry_id: int
    step_index: int
    group_index: int
    command: str
    args: dict[str, Any]
    target: str | None
    path_id: int | None
    status: str
    message: str | None
    output: dict[str, Any] | None
    latency_ms: int


@dataclass(frozen=True)
class RecallHit:
    entry: EntryRow
    session_name: str


def _session(row: sqlite3.Row | None) -> SessionRow | None:
    if row is None:
        return None
    return SessionRow(row["id"], row["name"], row["status"], row["created_at"], row["last_active_at"],
                      row["archived_at"], row["merged_into"])


def _entry(row: sqlite3.Row) -> EntryRow:
    return EntryRow(row["id"], row["session_id"], row["seq"], row["kind"], row["typed_text"], row["line_text"],
                    row["path_id"], row["path_name"], row["status"], bool(row["pinned"]), row["original_ref"],
                    row["created_at"])


# -- sessions -------------------------------------------------------------------


def get(conn: sqlite3.Connection, session_id: int) -> SessionRow | None:
    return _session(conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone())


def get_active(conn: sqlite3.Connection, name: str) -> SessionRow | None:
    return _session(
        conn.execute("SELECT * FROM sessions WHERE name = ? AND status = 'active'", (name,)).fetchone()
    )


def get_any(conn: sqlite3.Connection, name: str) -> SessionRow | None:
    return _session(conn.execute(
        "SELECT * FROM sessions WHERE name = ? ORDER BY status = 'active' DESC, id DESC LIMIT 1", (name,)
    ).fetchone())


def create(conn: sqlite3.Connection, name: str) -> SessionRow:
    try:
        cur = conn.execute("INSERT INTO sessions (name) VALUES (?)", (name,))
    except sqlite3.IntegrityError as exc:
        raise NameTaken(name) from exc
    row = get(conn, cur.lastrowid)
    assert row is not None
    return row


def rename(conn: sqlite3.Connection, session_id: int, name: str) -> None:
    try:
        conn.execute("UPDATE sessions SET name = ? WHERE id = ?", (name, session_id))
    except sqlite3.IntegrityError as exc:
        raise NameTaken(name) from exc


def delete(conn: sqlite3.Connection, session_id: int) -> None:
    """Hard delete (the only one in VectorScout). Entries, steps and links cascade."""
    with transaction(conn):
        conn.execute("DELETE FROM session_merges WHERE merged_session_id = ? OR source_session_id = ?",
                     (session_id, session_id))
        conn.execute("UPDATE sessions SET merged_into = NULL WHERE merged_into = ?", (session_id,))
        conn.execute("UPDATE usage_log SET session_id = NULL WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))


def touch(conn: sqlite3.Connection, session_id: int) -> None:
    conn.execute(f"UPDATE sessions SET last_active_at = {NOW} WHERE id = ?", (session_id,))


def set_last_output(conn: sqlite3.Connection, session_id: int, output: dict[str, Any] | None) -> None:
    value = None if output is None else json.dumps(output, ensure_ascii=False)
    conn.execute(f"UPDATE sessions SET last_output_json = ?, last_active_at = {NOW} WHERE id = ?",
                 (value, session_id))


def last_output(conn: sqlite3.Connection, session_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT last_output_json FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return json.loads(row["last_output_json"]) if row and row["last_output_json"] else None


def list_sessions(
    conn: sqlite3.Connection, path_id: int | None = None, include_archived: bool = False
) -> list[SessionSummary]:
    conditions, params = [], []
    if not include_archived:
        conditions.append("s.status = 'active'")
    if path_id is not None:
        conditions.append("s.id IN (SELECT session_id FROM session_paths WHERE path_id = ?)")
        params.append(path_id)
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    rows = conn.execute(
        f"SELECT s.*, "
        f"(SELECT COUNT(*) FROM session_entries e WHERE e.session_id = s.id) AS entries, "
        f"(SELECT group_concat(name, '\x1f') FROM (SELECT p.name FROM session_paths sp "
        f"  JOIN paths p ON p.id = sp.path_id WHERE sp.session_id = s.id ORDER BY sp.linked_at, p.id)) AS path_names "
        f"FROM sessions s {where} ORDER BY s.status = 'active' DESC, s.last_active_at DESC, s.id DESC",
        params,
    ).fetchall()
    return [
        SessionSummary(_session(r), r["entries"], r["path_names"].split("\x1f") if r["path_names"] else [])  # type: ignore[arg-type]
        for r in rows
    ]


# -- path links -----------------------------------------------------------------


def link(conn: sqlite3.Connection, session_id: int, path_id: int, kind: str = "auto") -> None:
    """Link a session to a path. A manual link is never downgraded to auto."""
    conn.execute(
        "INSERT INTO session_paths (session_id, path_id, link_kind) VALUES (?, ?, ?) "
        "ON CONFLICT(session_id, path_id) DO UPDATE SET link_kind = 'manual' WHERE excluded.link_kind = 'manual'",
        (session_id, path_id, kind),
    )


def unlink(conn: sqlite3.Connection, session_id: int, path_id: int) -> bool:
    cur = conn.execute("DELETE FROM session_paths WHERE session_id = ? AND path_id = ?", (session_id, path_id))
    return cur.rowcount > 0


def linked_path_ids(conn: sqlite3.Connection, session_id: int) -> list[int]:
    rows = conn.execute("SELECT path_id FROM session_paths WHERE session_id = ? ORDER BY path_id", (session_id,))
    return [r["path_id"] for r in rows]


# -- entries and steps ----------------------------------------------------------

_ENTRY_SELECT = (
    "SELECT e.*, p.name AS path_name FROM session_entries e LEFT JOIN paths p ON p.id = e.path_id "
)


def add_entry(
    conn: sqlite3.Connection,
    session_id: int,
    *,
    kind: str,
    typed_text: str,
    line_text: str | None,
    path_id: int | None,
    status: str = "failed",
) -> tuple[int, int]:
    """Insert the next entry (#n). Returns (entry id, seq).

    A command entry starts as `failed` and is updated when the line ends, so a
    crash mid-line never leaves it looking successful.
    """
    with transaction(conn):
        seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM session_entries WHERE session_id = ?",
                           (session_id,)).fetchone()[0]
        cur = conn.execute(
            "INSERT INTO session_entries (session_id, seq, kind, typed_text, line_text, path_id, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (session_id, seq, kind, typed_text, line_text, path_id, status),
        )
        touch(conn, session_id)
    return cur.lastrowid, seq


def set_entry_status(conn: sqlite3.Connection, entry_id: int, status: str) -> None:
    conn.execute("UPDATE session_entries SET status = ? WHERE id = ?", (status, entry_id))


def add_step(
    conn: sqlite3.Connection,
    entry_id: int,
    *,
    step_index: int,
    group_index: int,
    command: str,
    args: dict[str, Any],
    target: str | None,
    path_id: int | None,
    status: str,
    message: str | None = None,
    output: dict[str, Any] | None = None,
    model: str | None = None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    latency_ms: int = 0,
) -> int:
    cur = conn.execute(
        "INSERT INTO entry_steps (entry_id, step_index, group_index, command, args_json, target, path_id, status, "
        "message, output_json, model, input_tokens, output_tokens, latency_ms) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (entry_id, step_index, group_index, command, json.dumps(args, ensure_ascii=False), target, path_id,
         status, message, None if output is None else json.dumps(output, ensure_ascii=False), model,
         input_tokens, output_tokens, latency_ms),
    )
    return cur.lastrowid


def entries(conn: sqlite3.Connection, session_id: int, last: int | None = None) -> list[EntryRow]:
    if last is None:
        rows = conn.execute(_ENTRY_SELECT + "WHERE e.session_id = ? ORDER BY e.seq", (session_id,))
    else:
        rows = conn.execute(
            f"SELECT * FROM ({_ENTRY_SELECT} WHERE e.session_id = ? ORDER BY e.seq DESC LIMIT ?) ORDER BY seq",
            (session_id, last),
        )
    return [_entry(r) for r in rows]


def steps(conn: sqlite3.Connection, entry_ids: list[int]) -> dict[int, list[StepRow]]:
    out: dict[int, list[StepRow]] = {i: [] for i in entry_ids}
    if not entry_ids:
        return out
    marks = ",".join("?" * len(entry_ids))
    rows = conn.execute(
        f"SELECT * FROM entry_steps WHERE entry_id IN ({marks}) ORDER BY entry_id, step_index", entry_ids
    )
    for r in rows:
        out[r["entry_id"]].append(StepRow(
            r["entry_id"], r["step_index"], r["group_index"], r["command"], json.loads(r["args_json"]),
            r["target"], r["path_id"], r["status"], r["message"],
            json.loads(r["output_json"]) if r["output_json"] else None, r["latency_ms"],
        ))
    return out


def last_command_entry(conn: sqlite3.Connection, session_id: int) -> EntryRow | None:
    row = conn.execute(
        _ENTRY_SELECT + "WHERE e.session_id = ? AND e.kind = 'command' AND e.status IN ('ok', 'partial') "
        "ORDER BY e.seq DESC LIMIT 1",
        (session_id,),
    ).fetchone()
    return _entry(row) if row else None


def max_seq(conn: sqlite3.Connection, session_id: int) -> int:
    return conn.execute("SELECT COALESCE(MAX(seq), 0) FROM session_entries WHERE session_id = ?",
                        (session_id,)).fetchone()[0]


def set_pinned(conn: sqlite3.Connection, session_id: int, start: int, end: int) -> list[int]:
    with transaction(conn):
        conn.execute("UPDATE session_entries SET pinned = 1 WHERE session_id = ? AND seq BETWEEN ? AND ?",
                     (session_id, start, end))
        rows = conn.execute("SELECT seq FROM session_entries WHERE session_id = ? AND seq BETWEEN ? AND ? "
                            "ORDER BY seq", (session_id, start, end)).fetchall()
    return [r["seq"] for r in rows]


# -- recall (text of entries; Phase 3 searches every name of the concept) --------


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def search_entries(conn: sqlite3.Connection, terms: list[str], path_id: int | None = None
                   ) -> list[tuple[RecallHit, str]]:
    """Entries whose typed line, note or successful output contains any of `terms` (substring prefilter),
    each with the text that was searched so the caller can check whole words.

    Only active sessions are searched: a merged session already holds the
    entries of its archived originals.
    """
    if not terms:
        return []
    conds, params = [], []
    for term in terms:
        pattern = _like(term)
        conds.append("e.typed_text LIKE ? ESCAPE '\\' OR e.line_text LIKE ? ESCAPE '\\' OR EXISTS ("
                     "SELECT 1 FROM entry_steps st WHERE st.entry_id = e.id AND st.status = 'ok' "
                     "AND st.output_json LIKE ? ESCAPE '\\')")
        params += [pattern, pattern, pattern]
    scope = ""
    if path_id is not None:
        scope = "AND e.session_id IN (SELECT session_id FROM session_paths WHERE path_id = ?)"
        params.append(path_id)
    rows = conn.execute(
        "SELECT e.*, p.name AS path_name, s.name AS session_name, "
        "(SELECT group_concat(st.output_json, ' ') FROM entry_steps st WHERE st.entry_id = e.id "
        " AND st.status = 'ok') AS outputs FROM session_entries e "
        "JOIN sessions s ON s.id = e.session_id LEFT JOIN paths p ON p.id = e.path_id "
        "WHERE s.status = 'active' AND e.status IN ('ok', 'partial') "
        f"AND ({' OR '.join(f'({c})' for c in conds)}) {scope} ORDER BY e.created_at, e.id",
        params,
    ).fetchall()
    return [(RecallHit(_entry(r), r["session_name"]),
             " ".join(x for x in (r["typed_text"], r["line_text"], r["outputs"]) if x)) for r in rows]


# -- merge and restore ----------------------------------------------------------


def merge(conn: sqlite3.Connection, a: SessionRow, b: SessionRow, name: str) -> SessionRow:
    """Combine two sessions in time order; archive the originals (DATABASE.md §4.4)."""
    with transaction(conn):
        for src in (a, b):
            conn.execute(f"UPDATE sessions SET status = 'archived', archived_at = {NOW} WHERE id = ?", (src.id,))
        merged = create(conn, name)
        old = conn.execute(
            "SELECT e.*, s.name AS session_name FROM session_entries e JOIN sessions s ON s.id = e.session_id "
            "WHERE e.session_id IN (?, ?) ORDER BY e.created_at, e.id",
            (a.id, b.id),
        ).fetchall()
        for seq, row in enumerate(old, start=1):
            cur = conn.execute(
                "INSERT INTO session_entries (session_id, seq, kind, typed_text, line_text, path_id, status, "
                "pinned, original_ref, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (merged.id, seq, row["kind"], row["typed_text"], row["line_text"], row["path_id"], row["status"],
                 row["pinned"], row["original_ref"] or f"{row['session_name']}#{row['seq']}", row["created_at"]),
            )
            conn.execute(
                "INSERT INTO entry_steps (entry_id, step_index, group_index, command, args_json, target, path_id, "
                "status, message, output_json, model, input_tokens, output_tokens, latency_ms, created_at) "
                "SELECT ?, step_index, group_index, command, args_json, target, path_id, status, message, "
                "output_json, model, input_tokens, output_tokens, latency_ms, created_at "
                "FROM entry_steps WHERE entry_id = ?",
                (cur.lastrowid, row["id"]),
            )
        conn.execute(
            "INSERT INTO session_paths (session_id, path_id, link_kind) "
            "SELECT ?, path_id, MAX(link_kind) FROM session_paths WHERE session_id IN (?, ?) GROUP BY path_id",
            (merged.id, a.id, b.id),
        )
        latest = max((a, b), key=lambda s: (s.last_active_at, s.id))
        conn.execute(
            "UPDATE sessions SET last_output_json = (SELECT last_output_json FROM sessions WHERE id = ?), "
            "created_at = (SELECT MIN(created_at) FROM sessions WHERE id IN (?, ?)) WHERE id = ?",
            (latest.id, a.id, b.id, merged.id),
        )
        for src in (a, b):
            conn.execute("UPDATE sessions SET merged_into = ? WHERE id = ?", (merged.id, src.id))
            conn.execute("INSERT INTO session_merges (merged_session_id, source_session_id) VALUES (?, ?)",
                         (merged.id, src.id))
    result = get(conn, merged.id)
    assert result is not None
    return result


def merge_sources(conn: sqlite3.Connection, merged_id: int) -> list[SessionRow]:
    rows = conn.execute(
        "SELECT s.* FROM session_merges m JOIN sessions s ON s.id = m.source_session_id "
        "WHERE m.merged_session_id = ? ORDER BY s.id",
        (merged_id,),
    ).fetchall()
    return [s for s in map(_session, rows) if s is not None]


def restore(conn: sqlite3.Connection, merged: SessionRow) -> list[SessionRow]:
    """Undo a merge: re-activate the originals, archive the merged session."""
    sources = merge_sources(conn, merged.id)
    with transaction(conn):
        conn.execute(f"UPDATE sessions SET status = 'archived', archived_at = {NOW} WHERE id = ?", (merged.id,))
        for src in sources:
            if (clash := get_active(conn, src.name)) is not None and clash.id != src.id:
                raise NameTaken(src.name)
            conn.execute("UPDATE sessions SET status = 'active', archived_at = NULL, merged_into = NULL "
                         "WHERE id = ?", (src.id,))
    return [s for s in (get(conn, src.id) for src in sources) if s is not None]

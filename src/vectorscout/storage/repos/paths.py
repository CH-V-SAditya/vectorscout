"""`paths` and `path_merges` (docs/DATABASE.md §4.2).

Callers wrap changes in `storage.db.transaction()`; merge and restore open
their own so they are always all-or-nothing.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from vectorscout.storage.db import transaction

NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"


class NameTaken(ValueError):
    pass


@dataclass(frozen=True)
class PathRow:
    id: int
    name: str
    status: str
    created_at: str
    archived_at: str | None
    merged_into: int | None

    @property
    def archived(self) -> bool:
        return self.status == "archived"


@dataclass(frozen=True)
class PathSummary:
    path: PathRow
    sessions: int
    documents: int = 0


def _row(row: sqlite3.Row | None) -> PathRow | None:
    if row is None:
        return None
    return PathRow(row["id"], row["name"], row["status"], row["created_at"], row["archived_at"],
                   row["merged_into"])


def get(conn: sqlite3.Connection, path_id: int) -> PathRow | None:
    return _row(conn.execute("SELECT * FROM paths WHERE id = ?", (path_id,)).fetchone())


def get_active(conn: sqlite3.Connection, name: str) -> PathRow | None:
    return _row(conn.execute("SELECT * FROM paths WHERE name = ? AND status = 'active'", (name,)).fetchone())


def get_any(conn: sqlite3.Connection, name: str) -> PathRow | None:
    """The active path with this name, or else the most recently archived one."""
    return _row(conn.execute(
        "SELECT * FROM paths WHERE name = ? ORDER BY status = 'active' DESC, id DESC LIMIT 1", (name,)
    ).fetchone())


def create(conn: sqlite3.Connection, name: str) -> PathRow:
    try:
        cur = conn.execute("INSERT INTO paths (name) VALUES (?)", (name,))
    except sqlite3.IntegrityError as exc:
        raise NameTaken(name) from exc
    row = get(conn, cur.lastrowid)
    assert row is not None
    return row


def list_paths(conn: sqlite3.Connection, include_archived: bool = False) -> list[PathSummary]:
    where = "" if include_archived else "WHERE p.status = 'active'"
    rows = conn.execute(
        f"SELECT p.*, (SELECT COUNT(*) FROM session_paths sp WHERE sp.path_id = p.id) AS sessions, "
        f"(SELECT COUNT(*) FROM path_documents pd WHERE pd.path_id = p.id) AS documents "
        f"FROM paths p {where} ORDER BY p.status = 'active' DESC, p.name, p.id"
    ).fetchall()
    return [PathSummary(_row(r), r["sessions"], r["documents"]) for r in rows]  # type: ignore[arg-type]


def _archive(conn: sqlite3.Connection, path_id: int, merged_into: int | None = None) -> None:
    conn.execute(
        f"UPDATE paths SET status = 'archived', archived_at = {NOW}, merged_into = ? WHERE id = ?",
        (merged_into, path_id),
    )


def _activate(conn: sqlite3.Connection, path: PathRow) -> None:
    clash = get_active(conn, path.name)
    if clash is not None and clash.id != path.id:
        raise NameTaken(path.name)
    conn.execute(
        "UPDATE paths SET status = 'active', archived_at = NULL, merged_into = NULL WHERE id = ?", (path.id,)
    )


def merge(conn: sqlite3.Connection, a: PathRow, b: PathRow, name: str) -> PathRow:
    """Combine two active paths into a new one; archive the originals.

    Copies every session link and every document link (each document once).
    `path_concepts` (Phase 5) will be copied here when it exists.
    """
    with transaction(conn):
        _archive(conn, a.id)
        _archive(conn, b.id)
        merged = create(conn, name)
        for source in (a, b):
            conn.execute("UPDATE paths SET merged_into = ? WHERE id = ?", (merged.id, source.id))
            conn.execute("INSERT INTO path_merges (merged_path_id, source_path_id) VALUES (?, ?)",
                         (merged.id, source.id))
        conn.execute(
            "INSERT INTO session_paths (session_id, path_id, link_kind) "
            "SELECT session_id, ?, MAX(link_kind) FROM session_paths WHERE path_id IN (?, ?) "
            "GROUP BY session_id",
            (merged.id, a.id, b.id),
        )
        conn.execute(
            "INSERT INTO path_documents (path_id, document_id, added_by) "
            "SELECT ?, document_id, 'merge' FROM path_documents WHERE path_id IN (?, ?) GROUP BY document_id",
            (merged.id, a.id, b.id),
        )
    return merged


def merge_sources(conn: sqlite3.Connection, merged_id: int) -> list[PathRow]:
    rows = conn.execute(
        "SELECT p.* FROM path_merges m JOIN paths p ON p.id = m.source_path_id "
        "WHERE m.merged_path_id = ? ORDER BY p.id",
        (merged_id,),
    ).fetchall()
    return [r for r in map(_row, rows) if r is not None]


def restore(conn: sqlite3.Connection, merged: PathRow) -> list[PathRow]:
    """Undo a merge: re-activate the originals and archive the merged path.

    `path_merges` rows are kept as history; nothing is deleted.
    """
    sources = merge_sources(conn, merged.id)
    with transaction(conn):
        _archive(conn, merged.id)
        for source in sources:
            _activate(conn, source)
    return [p for p in (get(conn, s.id) for s in sources) if p is not None]

"""Knowledge graph: concept links, their evidence, builds and importance (docs/DATABASE.md §9). SQL for Phase 5."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from vectorscout.storage.db import transaction

NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"
DECIDED = ("ai_check", "ai_proposal", "user")  # never replaced by structure


@dataclass(frozen=True)
class NewEvidence:
    kind: str
    detail: str
    weight: float
    source_url: str


@dataclass
class NewEdge:
    from_concept: str
    to_concept: str
    type: str
    confidence: float
    status: str  # accepted | pending | rejected
    verified_by: str | None  # None while pending
    evidence: list[NewEvidence] = field(default_factory=list)


@dataclass(frozen=True)
class EdgeRow:
    id: int
    from_concept: str
    to_concept: str
    type: str
    confidence: float
    status: str
    verified_by: str | None


def _edge(r: sqlite3.Row) -> EdgeRow:
    return EdgeRow(r["id"], r["from_concept"], r["to_concept"], r["type"], r["confidence"], r["status"],
                   r["verified_by"])


def _insert(conn: sqlite3.Connection, edge: NewEdge) -> int | None:
    row = conn.execute(
        "INSERT INTO concept_edges (from_concept, to_concept, type, confidence, status, verified_by) "
        "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (from_concept, to_concept, type) DO NOTHING RETURNING id",
        (edge.from_concept, edge.to_concept, edge.type, edge.confidence, edge.status, edge.verified_by),
    ).fetchone()
    if row is None:
        return None
    conn.executemany("INSERT OR IGNORE INTO edge_evidence (edge_id, kind, detail, weight, source_url) "
                     "VALUES (?, ?, ?, ?, ?)",
                     [(row[0], e.kind, e.detail, e.weight, e.source_url) for e in edge.evidence])
    return row[0]


def _decided_pairs(conn: sqlite3.Connection) -> set[frozenset[str]]:
    rows = conn.execute("SELECT from_concept, to_concept FROM concept_edges WHERE type = 'prerequisite_of' "
                        f"AND verified_by IN {DECIDED}").fetchall()
    return {frozenset((r[0], r[1])) for r in rows}


def install(conn: sqlite3.Connection, edges: Iterable[NewEdge], keep: Iterable[str] = ()) -> int:
    """Replace the links made from structure (the bundled graph). Links the AI or the user decided stay, and
    so do links touching `keep` (concepts built online); a new link for a decided pair is skipped."""
    keep = list(keep)
    with transaction(conn):
        marks = ",".join("?" * len(keep))
        touching = f" AND from_concept NOT IN ({marks}) AND to_concept NOT IN ({marks})" if keep else ""
        conn.execute("DELETE FROM concept_edges WHERE (verified_by IS NULL OR verified_by = 'structure')"
                     + touching, (*keep, *keep))
        decided = _decided_pairs(conn)
        added = 0
        for edge in edges:
            if edge.type == "prerequisite_of" and frozenset((edge.from_concept, edge.to_concept)) in decided:
                continue
            added += _insert(conn, edge) is not None
        return added


def add_edges(conn: sqlite3.Connection, edges: Iterable[NewEdge]) -> int:
    """Links from an online build; an existing link for the same concepts and type is left alone."""
    with transaction(conn):
        decided = _decided_pairs(conn)
        return sum(_insert(conn, e) is not None for e in edges
                   if not (e.type == "prerequisite_of" and frozenset((e.from_concept, e.to_concept)) in decided))


def count(conn: sqlite3.Connection, type_: str | None = None, status: str | None = None) -> int:
    sql, args = "SELECT count(*) FROM concept_edges WHERE 1=1", []
    if type_:
        sql, args = sql + " AND type = ?", [*args, type_]
    if status:
        sql, args = sql + " AND status = ?", [*args, status]
    return conn.execute(sql, args).fetchone()[0]


def prerequisite_edges(conn: sqlite3.Connection, concept_id: str, depth: int,
                       statuses: Sequence[str] = ("accepted",)) -> list[EdgeRow]:
    """Prerequisite links within `depth` steps below a concept (DATABASE.md §9.1)."""
    marks = ",".join("?" * len(statuses))
    rows = conn.execute(f"""
        WITH RECURSIVE reach(id, depth) AS (
            SELECT ?, 0
            UNION
            SELECT e.from_concept, r.depth + 1 FROM concept_edges e JOIN reach r ON e.to_concept = r.id
            WHERE e.type = 'prerequisite_of' AND e.status IN ({marks}) AND r.depth < ?
        )
        SELECT * FROM concept_edges
        WHERE type = 'prerequisite_of' AND status IN ({marks})
          AND to_concept IN (SELECT id FROM reach WHERE depth < ?)
        ORDER BY id""", (concept_id, *statuses, depth, *statuses, depth)).fetchall()
    return [_edge(r) for r in rows]


def pending_into(conn: sqlite3.Connection, concept_ids: Sequence[str]) -> list[EdgeRow]:
    """Uncertain prerequisite links into any of these concepts."""
    if not concept_ids:
        return []
    rows = conn.execute(f"SELECT * FROM concept_edges WHERE type = 'prerequisite_of' AND status = 'pending' "
                        f"AND to_concept IN ({','.join('?' * len(concept_ids))}) ORDER BY id",
                        list(concept_ids)).fetchall()
    return [_edge(r) for r in rows]


def edges_of_type(conn: sqlite3.Connection, type_: str, statuses: Sequence[str] = ("accepted",)) -> list[EdgeRow]:
    marks = ",".join("?" * len(statuses))
    rows = conn.execute(f"SELECT * FROM concept_edges WHERE type = ? AND status IN ({marks}) ORDER BY id",
                        (type_, *statuses)).fetchall()
    return [_edge(r) for r in rows]


def edges_touching(conn: sqlite3.Connection, concept_id: str, types: Sequence[str],
                   statuses: Sequence[str] = ("accepted",)) -> list[EdgeRow]:
    t_marks, s_marks = ",".join("?" * len(types)), ",".join("?" * len(statuses))
    rows = conn.execute(f"SELECT * FROM concept_edges WHERE (from_concept = ? OR to_concept = ?) "
                        f"AND type IN ({t_marks}) AND status IN ({s_marks}) ORDER BY id",
                        (concept_id, concept_id, *types, *statuses)).fetchall()
    return [_edge(r) for r in rows]


def evidence(conn: sqlite3.Connection, edge_ids: Sequence[int]) -> dict[int, list[NewEvidence]]:
    out: dict[int, list[NewEvidence]] = {i: [] for i in edge_ids}
    for start in range(0, len(edge_ids), 500):
        part = list(edge_ids[start:start + 500])
        rows = conn.execute(f"SELECT * FROM edge_evidence WHERE edge_id IN ({','.join('?' * len(part))}) "
                            "ORDER BY edge_id, weight DESC", part).fetchall()
        for r in rows:
            out[r["edge_id"]].append(NewEvidence(r["kind"], r["detail"], r["weight"], r["source_url"]))
    return out


def evidence_kinds(conn: sqlite3.Connection, edge_ids: Sequence[int]) -> dict[int, set[str]]:
    """Each link's kinds of supporting evidence (what `foundation` needs to tell confirmed links from suggested
    ones). AI notes count only when they name the link as a foundation (weight 1): a "related, not a foundation"
    note (0.5) or a "not named" note (negative) is not support."""
    out: dict[int, set[str]] = {i: set() for i in edge_ids}
    for start in range(0, len(edge_ids), 500):
        part = list(edge_ids[start:start + 500])
        marks = ",".join("?" * len(part))
        for r in conn.execute(f"SELECT edge_id, kind FROM edge_evidence WHERE edge_id IN ({marks}) "
                              "AND (substr(kind, 1, 3) != 'ai_' OR weight >= 1.0)", part):
            out[r["edge_id"]].add(r["kind"])
    return out


def note(conn: sqlite3.Connection, edge_id: int, note_: NewEvidence) -> None:
    """Record one more piece of evidence for a link, without changing its status."""
    with transaction(conn):
        add_evidence(conn, edge_id, note_)


def decide(conn: sqlite3.Connection, edge_id: int, *, reverse: bool, accept: bool, verified_by: str,
           note: NewEvidence) -> None:
    """Settle a pending link: accept it (possibly the other way round) or reject it; the decision is evidence."""
    with transaction(conn):
        row = conn.execute("SELECT * FROM concept_edges WHERE id = ?", (edge_id,)).fetchone()
        if row is None:
            return
        status = "accepted" if accept else "rejected"
        if reverse:
            conn.execute("DELETE FROM concept_edges WHERE from_concept = ? AND to_concept = ? AND type = ?",
                         (row["to_concept"], row["from_concept"], row["type"]))
            conn.execute("UPDATE concept_edges SET from_concept = to_concept, to_concept = from_concept, "
                         "status = ?, verified_by = ? WHERE id = ?", (status, verified_by, edge_id))
            conn.execute("DELETE FROM edge_evidence WHERE edge_id = ? AND kind <> 'ai_check'", (edge_id,))
        else:
            conn.execute("UPDATE concept_edges SET status = ?, verified_by = ? WHERE id = ?",
                         (status, verified_by, edge_id))
        conn.execute("INSERT OR REPLACE INTO edge_evidence (edge_id, kind, detail, weight, source_url) "
                     "VALUES (?, ?, ?, ?, ?)", (edge_id, note.kind, note.detail, note.weight, note.source_url))


def edge(conn: sqlite3.Connection, from_concept: str, to_concept: str, type_: str) -> EdgeRow | None:
    row = conn.execute("SELECT * FROM concept_edges WHERE from_concept = ? AND to_concept = ? AND type = ?",
                       (from_concept, to_concept, type_)).fetchone()
    return _edge(row) if row else None


def linked(conn: sqlite3.Connection, a: str, b: str) -> list[EdgeRow]:
    """Every link between two concepts, of any type and direction."""
    rows = conn.execute("SELECT * FROM concept_edges WHERE (from_concept = ? AND to_concept = ?) "
                        "OR (from_concept = ? AND to_concept = ?) ORDER BY id", (a, b, b, a)).fetchall()
    return [_edge(r) for r in rows]


def confirm(conn: sqlite3.Connection, edge_id: int, verified_by: str, note: NewEvidence) -> None:
    """Accept a link (or keep it accepted) and record why."""
    with transaction(conn):
        conn.execute("UPDATE concept_edges SET status = 'accepted', verified_by = ? WHERE id = ?",
                     (verified_by, edge_id))
        add_evidence(conn, edge_id, note)


def add_evidence(conn: sqlite3.Connection, edge_id: int, note: NewEvidence) -> None:
    conn.execute("INSERT OR IGNORE INTO edge_evidence (edge_id, kind, detail, weight, source_url) "
                 "VALUES (?, ?, ?, ?, ?)", (edge_id, note.kind, note.detail, note.weight, note.source_url))


def insert(conn: sqlite3.Connection, edge_: NewEdge) -> int | None:
    with transaction(conn):
        return _insert(conn, edge_)


def demote(conn: sqlite3.Connection, edge_ids: Sequence[int]) -> None:
    """Accepted structural links that formed a cycle become pending: the AI decides them."""
    with transaction(conn):
        conn.executemany("UPDATE concept_edges SET status = 'pending', verified_by = NULL "
                         "WHERE id = ? AND verified_by = 'structure'", [(i,) for i in edge_ids])


# -- builds -------------------------------------------------------------------------------


def build(conn: sqlite3.Connection, concept_id: str) -> tuple[str, int] | None:
    row = conn.execute("SELECT status, ai_checks FROM graph_builds WHERE concept_id = ?", (concept_id,)).fetchone()
    return (row[0], row[1]) if row else None


def built_concepts(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT concept_id FROM graph_builds WHERE status = 'built'")]


def save_build(conn: sqlite3.Connection, concept_id: str, status: str, depth: int, ai_checks: int = 0) -> None:
    built_at = NOW if status == "built" else "NULL"
    conn.execute(f"INSERT INTO graph_builds (concept_id, status, built_at, depth, ai_checks) "
                 f"VALUES (?, ?, {built_at}, ?, ?) ON CONFLICT (concept_id) DO UPDATE SET "
                 f"status = excluded.status, built_at = coalesce(excluded.built_at, built_at), "
                 f"depth = excluded.depth, ai_checks = ai_checks + excluded.ai_checks",
                 (concept_id, status, depth, ai_checks))


# -- importance -----------------------------------------------------------------------------


@dataclass(frozen=True)
class ImportanceRow:
    concept_id: str
    score: float
    doc_count: int
    source_count: int
    computed_at: str


def importance(conn: sqlite3.Connection, domain_id: str) -> list[ImportanceRow]:
    rows = conn.execute("SELECT concept_id, score, doc_count, source_count, computed_at FROM concept_importance "
                        "WHERE domain_id = ? ORDER BY score DESC, doc_count DESC, concept_id", (domain_id,))
    return [ImportanceRow(*r) for r in rows]


def save_importance(conn: sqlite3.Connection, domain_id: str, rows: Iterable[tuple[str, float, int, int]]) -> None:
    with transaction(conn):
        conn.execute("DELETE FROM concept_importance WHERE domain_id = ?", (domain_id,))
        conn.executemany("INSERT INTO concept_importance (domain_id, concept_id, score, doc_count, source_count) "
                         "VALUES (?, ?, ?, ?, ?)", [(domain_id, *r) for r in rows])


def usage_counts(conn: sqlite3.Connection, concept_ids: Sequence[str]) -> dict[str, tuple[int, int]]:
    """Concept → (documents mentioning it, distinct sources of those documents)."""
    out: dict[str, tuple[int, int]] = {}
    for start in range(0, len(concept_ids), 500):
        part = list(concept_ids[start:start + 500])
        rows = conn.execute(f"""
            SELECT m.concept_id, count(DISTINCT c.document_id),
                   count(DISTINCT coalesce(d.source_id, d.publisher, d.kind))
            FROM mentions m JOIN chunks c ON c.id = m.chunk_id JOIN documents d ON d.id = c.document_id
            WHERE m.concept_id IN ({','.join('?' * len(part))}) GROUP BY m.concept_id""", part).fetchall()
        out.update({r[0]: (r[1], r[2]) for r in rows})
    return out

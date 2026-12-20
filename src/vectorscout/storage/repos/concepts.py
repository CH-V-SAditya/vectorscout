"""Concepts, aliases, mentions and their caches (docs/DATABASE.md §7). The only SQL for Phase 3."""

from __future__ import annotations

import json
import sqlite3
import struct
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from vectorscout.storage.db import transaction

NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"


@dataclass
class NewConcept:
    id: str
    label: str
    description: str | None
    status: str  # canonical | provisional
    origin: str  # seed | lookup | acronym | topic | user
    wikidata_url: str | None = None
    wikipedia_url: str | None = None
    aliases: list[tuple[str, str, str]] = field(default_factory=list)  # (alias, alias_norm, origin)


@dataclass(frozen=True)
class ConceptRow:
    id: str
    label: str
    description: str | None
    wikidata_url: str | None
    wikipedia_url: str | None
    status: str
    merged_into: str | None
    origin: str

    @property
    def url(self) -> str | None:
        return self.wikipedia_url or self.wikidata_url


@dataclass(frozen=True)
class AliasRow:
    alias_norm: str
    alias: str
    concept_id: str
    origin: str


@dataclass(frozen=True)
class ChunkText:
    id: int
    document_id: int
    title: str
    text: str


@dataclass(frozen=True)
class NewMention:
    chunk_id: int
    concept_id: str
    surface: str
    char_start: int
    method: str
    confidence: float


def _row(r: sqlite3.Row) -> ConceptRow:
    return ConceptRow(r["id"], r["label"], r["description"], r["wikidata_url"], r["wikipedia_url"], r["status"],
                      r["merged_into"], r["origin"])


# -- concepts and aliases ---------------------------------------------------------


def count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT count(*) FROM concepts WHERE status <> 'merged'").fetchone()[0]


def alias_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT count(*) FROM aliases").fetchone()[0]


def dictionary_version(conn: sqlite3.Connection) -> tuple[int, int, int]:
    """Changes whenever an alias is added or moved, or a concept is merged: the matcher must be rebuilt."""
    row = conn.execute("SELECT (SELECT count(*) FROM aliases), (SELECT COALESCE(max(rowid), 0) FROM aliases), "
                       "(SELECT count(*) FROM concepts WHERE status = 'merged')").fetchone()
    return (row[0], row[1], row[2])


def insert_many(conn: sqlite3.Connection, concepts: Iterable[NewConcept]) -> int:
    """Insert concepts and their aliases; existing concepts keep their row but gain new aliases."""
    added = 0
    with transaction(conn):
        for c in concepts:
            cur = conn.execute(
                "INSERT OR IGNORE INTO concepts (id, label, description, wikidata_url, wikipedia_url, status, origin) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (c.id, c.label, c.description, c.wikidata_url, c.wikipedia_url, c.status, c.origin),
            )
            added += cur.rowcount
            add_aliases(conn, c.id, c.aliases)
    return added


def add_aliases(conn: sqlite3.Connection, concept_id: str, aliases: Iterable[tuple[str, str, str]]) -> None:
    conn.executemany("INSERT OR IGNORE INTO aliases (alias_norm, concept_id, alias, origin) VALUES (?, ?, ?, ?)",
                     [(norm, concept_id, alias, origin) for alias, norm, origin in aliases if norm])


def get(conn: sqlite3.Connection, concept_id: str) -> ConceptRow | None:
    """The concept, following a merge to the concept it was merged into."""
    for _ in range(5):
        r = conn.execute("SELECT * FROM concepts WHERE id = ?", (concept_id,)).fetchone()
        if r is None or r["merged_into"] is None:
            return _row(r) if r else None
        concept_id = r["merged_into"]
    return None


def get_many(conn: sqlite3.Connection, ids: Iterable[str]) -> dict[str, ConceptRow]:
    ids = list(dict.fromkeys(ids))
    out: dict[str, ConceptRow] = {}
    for start in range(0, len(ids), 500):
        part = ids[start:start + 500]
        rows = conn.execute(f"SELECT * FROM concepts WHERE id IN ({','.join('?' * len(part))})", part).fetchall()
        out.update({r["id"]: _row(r) for r in rows})
    return out


def all_aliases(conn: sqlite3.Connection) -> list[AliasRow]:
    rows = conn.execute(
        "SELECT a.alias_norm, a.alias, a.concept_id, a.origin FROM aliases a "
        "JOIN concepts c ON c.id = a.concept_id WHERE c.status <> 'merged'"
    ).fetchall()
    return [AliasRow(r[0], r[1], r[2], r[3]) for r in rows]


def by_alias(conn: sqlite3.Connection, alias_norm: str) -> list[ConceptRow]:
    rows = conn.execute(
        "SELECT DISTINCT c.* FROM aliases a JOIN concepts c ON c.id = a.concept_id "
        "WHERE a.alias_norm = ? AND c.status <> 'merged' ORDER BY c.status, c.id",
        (alias_norm,),
    ).fetchall()
    return [_row(r) for r in rows]


def aliases_of(conn: sqlite3.Connection, concept_id: str) -> list[AliasRow]:
    rows = conn.execute("SELECT alias_norm, alias, concept_id, origin FROM aliases WHERE concept_id = ? "
                        "ORDER BY origin <> 'label', length(alias)", (concept_id,)).fetchall()
    return [AliasRow(r[0], r[1], r[2], r[3]) for r in rows]


def merge(conn: sqlite3.Connection, from_id: str, into_id: str) -> None:
    """A provisional concept turned out to be a known one: move its mentions and aliases, keep a pointer."""
    with transaction(conn):
        conn.execute("INSERT OR IGNORE INTO mentions (chunk_id, concept_id, surface, char_start, method, confidence) "
                     "SELECT chunk_id, ?, surface, char_start, method, confidence FROM mentions WHERE concept_id = ?",
                     (into_id, from_id))
        conn.execute("DELETE FROM mentions WHERE concept_id = ?", (from_id,))
        conn.execute("INSERT OR IGNORE INTO aliases (alias_norm, concept_id, alias, origin) "
                     "SELECT alias_norm, ?, alias, origin FROM aliases WHERE concept_id = ?", (into_id, from_id))
        conn.execute("DELETE FROM aliases WHERE concept_id = ?", (from_id,))
        conn.execute(f"UPDATE concepts SET status = 'merged', merged_into = ?, updated_at = {NOW} WHERE id = ?",
                     (into_id, from_id))
        conn.execute("UPDATE concept_lookups SET concept_id = ? WHERE concept_id = ?", (into_id, from_id))


# -- chunks and mentions ----------------------------------------------------------


def unlinked_chunks(conn: sqlite3.Connection, document_ids: Sequence[int] | None = None,
                    path_id: int | None = None, limit: int = 2000) -> list[ChunkText]:
    sql = ("SELECT c.id, c.document_id, d.title, c.text FROM chunks c JOIN documents d ON d.id = c.document_id "
           "WHERE c.linked_at IS NULL")
    params: list = []
    if document_ids is not None:
        if not document_ids:
            return []
        sql += f" AND c.document_id IN ({','.join('?' * len(document_ids))})"
        params += list(document_ids)
    if path_id is not None:
        sql += " AND c.document_id IN (SELECT document_id FROM path_documents WHERE path_id = ?)"
        params.append(path_id)
    rows = conn.execute(sql + " ORDER BY c.id LIMIT ?", [*params, limit]).fetchall()
    return [ChunkText(r[0], r[1], r[2], r[3]) for r in rows]


def chunks_matching(conn: sqlite3.Connection, fts_match: str, limit: int = 500) -> list[ChunkText]:
    """Chunks whose text contains an FTS phrase (used to backfill mentions of a newly added concept)."""
    rows = conn.execute(
        "SELECT c.id, c.document_id, d.title, c.text FROM chunks_fts f JOIN chunks c ON c.id = f.rowid "
        "JOIN documents d ON d.id = c.document_id WHERE chunks_fts MATCH ? LIMIT ?",
        (fts_match, limit),
    ).fetchall()
    return [ChunkText(r[0], r[1], r[2], r[3]) for r in rows]


def chunk_vectors(conn: sqlite3.Connection, chunk_ids: Sequence[int]) -> dict[int, list[float]]:
    out: dict[int, list[float]] = {}
    ids = list(chunk_ids)
    for start in range(0, len(ids), 500):
        part = ids[start:start + 500]
        rows = conn.execute(f"SELECT chunk_id, embedding FROM chunk_vectors WHERE chunk_id IN "
                            f"({','.join('?' * len(part))})", part).fetchall()
        for chunk_id, blob in rows:
            out[chunk_id] = list(struct.unpack(f"{len(blob) // 4}f", blob))
    return out


def save_mentions(conn: sqlite3.Connection, chunk_ids: Sequence[int], mentions: Iterable[NewMention],
                  *, replace: bool = True) -> int:
    """Write the mentions of these chunks (replacing earlier ones) and mark the chunks as linked."""
    rows = [(m.chunk_id, m.concept_id, m.surface, m.char_start, m.method, round(m.confidence, 3)) for m in mentions]
    with transaction(conn):
        if replace:
            conn.executemany("DELETE FROM mentions WHERE chunk_id = ?", [(i,) for i in chunk_ids])
        before = conn.total_changes
        conn.executemany("INSERT OR IGNORE INTO mentions (chunk_id, concept_id, surface, char_start, method, "
                         "confidence) VALUES (?, ?, ?, ?, ?, ?)", rows)
        written = conn.total_changes - before
        conn.executemany(f"UPDATE chunks SET linked_at = {NOW} WHERE id = ?", [(i,) for i in chunk_ids])
    return written


def mention_counts(conn: sqlite3.Connection, concept_ids: Iterable[str]) -> dict[str, int]:
    ids = list(concept_ids)
    if not ids:
        return {}
    rows = conn.execute(f"SELECT concept_id, count(*) FROM mentions WHERE concept_id IN ({','.join('?' * len(ids))}) "
                        "GROUP BY concept_id", ids).fetchall()
    return {r[0]: r[1] for r in rows}


def concepts_in_documents(conn: sqlite3.Connection, document_ids: Sequence[int]) -> list[tuple[str, int]]:
    """(concept, number of documents mentioning it), most widespread first."""
    if not document_ids:
        return []
    rows = conn.execute(
        "SELECT m.concept_id, count(DISTINCT c.document_id) AS n FROM mentions m JOIN chunks c ON c.id = m.chunk_id "
        f"WHERE c.document_id IN ({','.join('?' * len(document_ids))}) GROUP BY m.concept_id "
        "ORDER BY n DESC, m.concept_id",
        list(document_ids),
    ).fetchall()
    return [(r[0], r[1]) for r in rows]


def documents_of(conn: sqlite3.Connection, concept_id: str) -> list[int]:
    rows = conn.execute("SELECT DISTINCT c.document_id FROM mentions m JOIN chunks c ON c.id = m.chunk_id "
                        "WHERE m.concept_id = ? ORDER BY c.document_id", (concept_id,)).fetchall()
    return [r[0] for r in rows]


def chunks_mentioning(conn: sqlite3.Connection, concept_id: str, limit: int) -> list[tuple[int, int, str]]:
    """(document ID, chunk ID, text): each document's chunk that mentions the concept most, documents with the
    most mentions first, newest first on ties."""
    rows = conn.execute(
        "WITH per_chunk AS (SELECT c.document_id AS doc, c.id AS chunk, c.text AS text, count(*) AS n "
        "FROM mentions m JOIN chunks c ON c.id = m.chunk_id WHERE m.concept_id = ? GROUP BY c.id), "
        "ranked AS (SELECT doc, chunk, text, n, sum(n) OVER (PARTITION BY doc) AS total, "
        "row_number() OVER (PARTITION BY doc ORDER BY n DESC, chunk) AS r FROM per_chunk) "
        "SELECT doc, chunk, text FROM ranked WHERE r = 1 ORDER BY total DESC, doc DESC LIMIT ?",
        (concept_id, limit)).fetchall()
    return [(r[0], r[1], r[2]) for r in rows]


def unbacked_provisional(conn: sqlite3.Connection) -> list[str]:
    """Provisional concepts without a single mention: a citation-contract violation."""
    rows = conn.execute("SELECT id FROM concepts WHERE status = 'provisional' AND NOT EXISTS "
                        "(SELECT 1 FROM mentions m WHERE m.concept_id = concepts.id)").fetchall()
    return [r[0] for r in rows]


def delete_unbacked_provisional(conn: sqlite3.Connection) -> int:
    with transaction(conn):
        cur = conn.execute("DELETE FROM concepts WHERE status = 'provisional' AND NOT EXISTS "
                           "(SELECT 1 FROM mentions m WHERE m.concept_id = concepts.id)")
    return cur.rowcount


# -- caches -----------------------------------------------------------------------


def concept_vectors(conn: sqlite3.Connection, ids: Sequence[str], model: str) -> dict[str, list[float]]:
    if not ids:
        return {}
    rows = conn.execute(f"SELECT concept_id, vector FROM concept_vectors WHERE model = ? AND concept_id IN "
                        f"({','.join('?' * len(ids))})", [model, *ids]).fetchall()
    return {r[0]: list(struct.unpack(f"{len(r[1]) // 4}f", r[1])) for r in rows}


def save_concept_vectors(conn: sqlite3.Connection, vectors: dict[str, Sequence[float]], model: str) -> None:
    with transaction(conn):
        conn.executemany("INSERT OR REPLACE INTO concept_vectors (concept_id, model, vector) VALUES (?, ?, ?)",
                         [(cid, model, struct.pack(f"{len(v)}f", *v)) for cid, v in vectors.items()])


def decision(conn: sqlite3.Connection, kind: str, key_hash: str) -> dict | None:
    row = conn.execute("SELECT result_json FROM ai_decisions WHERE kind = ? AND key_hash = ?",
                       (kind, key_hash)).fetchone()
    return json.loads(row[0]) if row else None


def save_decisions(conn: sqlite3.Connection, kind: str, results: dict[str, dict], model: str) -> None:
    with transaction(conn):
        conn.executemany("INSERT OR REPLACE INTO ai_decisions (kind, key_hash, result_json, model) VALUES (?, ?, ?, ?)",
                         [(kind, key, json.dumps(result), model) for key, result in results.items()])


def lookup(conn: sqlite3.Connection, query_key: str, max_age_s: int | None = None) -> tuple[bool, str | None]:
    """(looked up before, concept found). A miss older than `max_age_s` counts as not looked up."""
    row = conn.execute("SELECT concept_id, (julianday('now') - julianday(looked_up_at)) * 86400 AS age "
                       "FROM concept_lookups WHERE query_key = ?", (query_key,)).fetchone()
    if row is None or (row[0] is None and max_age_s is not None and row[1] > max_age_s):
        return False, None
    return True, row[0]


def save_lookup(conn: sqlite3.Connection, query_key: str, concept_id: str | None) -> None:
    with transaction(conn):
        conn.execute(f"INSERT INTO concept_lookups (query_key, concept_id) VALUES (?, ?) "
                     f"ON CONFLICT(query_key) DO UPDATE SET concept_id = excluded.concept_id, looked_up_at = {NOW}",
                     (query_key, concept_id))

"""Documents, identifiers, chunks, vectors, path links and the search memo.

docs/DATABASE.md §6. Storing a document is one transaction: the row, its
identifiers, chunks (with their keyword index, kept by triggers), vectors and
the path link either all land or none do.
"""

from __future__ import annotations

import json
import sqlite3
import struct
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field

from vectorscout.storage.db import transaction

NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"


@dataclass
class NewDocument:
    """A document ready to store (built from a fetched SourceDocument)."""

    kind: str
    title: str
    url: str
    content_hash: str
    publisher: str | None = None
    authors: list[str] = field(default_factory=list)
    published_at: str | None = None
    abstract: str | None = None
    body_text: str | None = None
    image_url: str | None = None
    tags: list[str] = field(default_factory=list)
    identifiers: list[tuple[str, str]] = field(default_factory=list)  # (scheme, value)
    source_id: int | None = None


@dataclass
class NewChunk:
    seq: int
    text: str
    char_start: int
    char_end: int
    token_count: int
    vector: Sequence[float] | None = None


@dataclass(frozen=True)
class DocumentRow:
    id: int
    kind: str
    title: str
    url: str
    publisher: str | None
    authors: list[str]
    published_at: str | None
    abstract: str | None
    identifiers: dict[str, str]
    fetched_at: str | None = None


@dataclass(frozen=True)
class ChunkHit:
    chunk_id: int
    document_id: int
    text: str
    score: float  # BM25 (lower is better) or cosine distance (lower is better)


def pack_vector(vector: Sequence[float]) -> bytes:
    return struct.pack(f"{len(vector)}f", *vector)


# -- lookups ------------------------------------------------------------------


def find_existing(conn: sqlite3.Connection, doc: NewDocument) -> int | None:
    """Deduplication order (DATABASE.md §6.1): identifier, then URL, then content hash."""
    for scheme, value in doc.identifiers:
        row = conn.execute("SELECT document_id FROM document_identifiers WHERE scheme = ? AND value = ?",
                           (scheme, value)).fetchone()
        if row:
            return row[0]
    row = conn.execute("SELECT id FROM documents WHERE url = ?", (doc.url,)).fetchone()
    if row:
        return row[0]
    row = conn.execute("SELECT id FROM documents WHERE content_hash = ? ORDER BY id LIMIT 1",
                       (doc.content_hash,)).fetchone()
    return row[0] if row else None


def get_many(conn: sqlite3.Connection, ids: Iterable[int]) -> dict[int, DocumentRow]:
    ids = list(dict.fromkeys(ids))
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    idents: dict[int, dict[str, str]] = {}
    for r in conn.execute(f"SELECT document_id, scheme, value FROM document_identifiers "
                          f"WHERE document_id IN ({marks})", ids):
        idents.setdefault(r[0], {})[r[1]] = r[2]
    out = {}
    for r in conn.execute(f"SELECT id, kind, title, url, publisher, authors_json, published_at, abstract, "
                          f"fetched_at FROM documents WHERE id IN ({marks})", ids):
        out[r[0]] = DocumentRow(r[0], r[1], r[2], r[3], r[4], json.loads(r[5]), r[6], r[7],
                                idents.get(r[0], {}), r[8])
    return out


def image_urls(conn: sqlite3.Connection, urls: Iterable[str]) -> dict[str, str]:
    """{document URL: its image URL} for stored documents that came with an image (feeds, HF papers)."""
    urls = list(dict.fromkeys(urls))
    out: dict[str, str] = {}
    for start in range(0, len(urls), 500):
        part = urls[start:start + 500]
        marks = ",".join("?" * len(part))
        for r in conn.execute(f"SELECT url, image_url FROM documents WHERE url IN ({marks}) "
                              f"AND image_url IS NOT NULL AND image_url != ''", part):
            out[r[0]] = r[1]
    return out


def count_for_path(conn: sqlite3.Connection, path_id: int) -> int:
    return conn.execute("SELECT count(*) FROM path_documents WHERE path_id = ?", (path_id,)).fetchone()[0]


def path_document_ids(conn: sqlite3.Connection, path_id: int) -> set[int]:
    return {r[0] for r in conn.execute("SELECT document_id FROM path_documents WHERE path_id = ?", (path_id,))}


def has_chunks(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM chunks LIMIT 1").fetchone() is not None


# -- writes -------------------------------------------------------------------


def _merge_identifiers(conn: sqlite3.Connection, doc_id: int, identifiers: list[tuple[str, str]]) -> None:
    conn.executemany("INSERT OR IGNORE INTO document_identifiers (document_id, scheme, value) VALUES (?, ?, ?)",
                     [(doc_id, s, v) for s, v in identifiers])


def store(conn: sqlite3.Connection, doc: NewDocument, chunks: list[NewChunk], *,
          path_id: int | None, added_by: str) -> tuple[int, bool]:
    """Insert a document with its chunks and vectors, or reuse the existing copy.

    Returns (document_id, created). An existing document gains any new
    identifiers and, if it had no abstract, the new one; its chunks are kept.
    """
    with transaction(conn):
        existing = find_existing(conn, doc)
        if existing is not None:
            _merge_identifiers(conn, existing, doc.identifiers)
            if doc.abstract:
                conn.execute("UPDATE documents SET abstract = ? WHERE id = ? AND (abstract IS NULL OR abstract = '')",
                             (doc.abstract, existing))
            if not conn.execute("SELECT 1 FROM chunks WHERE document_id = ?", (existing,)).fetchone():
                _insert_chunks(conn, existing, chunks)
            doc_id, created = existing, False
        else:
            cur = conn.execute(
                "INSERT INTO documents (kind, title, url, source_id, publisher, authors_json, published_at, "
                "abstract, body_text, content_hash, image_url, tags_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (doc.kind, doc.title, doc.url, doc.source_id, doc.publisher,
                 json.dumps(doc.authors, ensure_ascii=False), doc.published_at, doc.abstract, doc.body_text,
                 doc.content_hash, doc.image_url, json.dumps(doc.tags, ensure_ascii=False)),
            )
            doc_id, created = cur.lastrowid, True
            _merge_identifiers(conn, doc_id, doc.identifiers)
            _insert_chunks(conn, doc_id, chunks)
        if path_id is not None:
            link_path(conn, path_id, doc_id, added_by)
    return doc_id, created


def _insert_chunks(conn: sqlite3.Connection, doc_id: int, chunks: list[NewChunk]) -> None:
    for ch in chunks:
        cur = conn.execute(
            "INSERT INTO chunks (document_id, seq, text, char_start, char_end, token_count) VALUES (?, ?, ?, ?, ?, ?)",
            (doc_id, ch.seq, ch.text, ch.char_start, ch.char_end, ch.token_count),
        )
        if ch.vector is not None:
            conn.execute("INSERT INTO chunk_vectors (chunk_id, embedding) VALUES (?, ?)",
                         (cur.lastrowid, pack_vector(ch.vector)))


def link_path(conn: sqlite3.Connection, path_id: int, doc_id: int, added_by: str) -> bool:
    cur = conn.execute("INSERT OR IGNORE INTO path_documents (path_id, document_id, added_by) VALUES (?, ?, ?)",
                       (path_id, doc_id, added_by))
    return cur.rowcount > 0


def link_many(conn: sqlite3.Connection, path_id: int, doc_ids: Iterable[int], added_by: str) -> int:
    with transaction(conn):
        return sum(link_path(conn, path_id, d, added_by) for d in doc_ids)


def delete(conn: sqlite3.Connection, doc_id: int) -> None:
    """Remove a document everywhere (chunks, keyword index and vectors follow)."""
    with transaction(conn):
        conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))


# -- retrieval (docs/DATABASE.md §6.3) -----------------------------------------


def keyword_search(conn: sqlite3.Connection, match: str, path_id: int | None, limit: int = 30) -> list[ChunkHit]:
    """BM25 keyword search over one path's documents, or over the whole library (path_id None)."""
    scope = "JOIN path_documents pd ON pd.document_id = c.document_id AND pd.path_id = ? " if path_id else ""
    params = ((path_id,) if path_id else ()) + (match, limit)
    rows = conn.execute(
        "SELECT c.id, c.document_id, c.text, bm25(chunks_fts) AS score "
        "FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid " + scope +
        "WHERE chunks_fts MATCH ? ORDER BY score LIMIT ?", params)
    return [ChunkHit(r[0], r[1], r[2], r[3]) for r in rows]


def vector_search(conn: sqlite3.Connection, vector: Sequence[float], path_id: int | None, limit: int = 30,
                  k: int = 200) -> list[ChunkHit]:
    scope = "JOIN path_documents pd ON pd.document_id = c.document_id AND pd.path_id = ? " if path_id else ""
    params = (pack_vector(vector), k) + ((path_id,) if path_id else ()) + (limit,)
    rows = conn.execute(
        "WITH knn AS (SELECT chunk_id, distance FROM chunk_vectors WHERE embedding MATCH ? AND k = ?) "
        "SELECT c.id, c.document_id, c.text, knn.distance FROM knn "
        "JOIN chunks c ON c.id = knn.chunk_id " + scope + "ORDER BY knn.distance LIMIT ?", params)
    return [ChunkHit(r[0], r[1], r[2], r[3]) for r in rows]


# -- vectors made on first use (P4) -------------------------------------------------


def chunks_without_vectors(conn: sqlite3.Connection, doc_ids: Sequence[int],
                           first_only: bool = False) -> list[tuple[int, str]]:
    """(chunk_id, text) of these documents' chunks that have no vector yet (only opening chunks if asked)."""
    out: list[tuple[int, str]] = []
    first = "AND c.seq = 0 " if first_only else ""
    for part in _batches(list(doc_ids)):
        marks = ",".join("?" * len(part))
        out += [(r[0], r[1]) for r in conn.execute(
            f"SELECT c.id, c.text FROM chunks c WHERE c.document_id IN ({marks}) " + first +
            "AND NOT EXISTS (SELECT 1 FROM chunk_vectors v WHERE v.chunk_id = c.id) ORDER BY c.id", part)]
    return out


def save_vectors(conn: sqlite3.Connection, vectors: Sequence[tuple[int, Sequence[float]]]) -> None:
    with transaction(conn):
        for chunk_id, vector in vectors:
            conn.execute("DELETE FROM chunk_vectors WHERE chunk_id = ?", (chunk_id,))
            conn.execute("INSERT INTO chunk_vectors (chunk_id, embedding) VALUES (?, ?)",
                         (chunk_id, pack_vector(vector)))


def lead_vectors(conn: sqlite3.Connection, doc_ids: Sequence[int]) -> dict[int, list[float]]:
    """Each document's first-chunk vector (title and opening), where it has one."""
    out: dict[int, list[float]] = {}
    for part in _batches(list(doc_ids)):
        marks = ",".join("?" * len(part))
        for doc_id, blob in conn.execute(
                f"SELECT c.document_id, v.embedding FROM chunks c JOIN chunk_vectors v ON v.chunk_id = c.id "
                f"WHERE c.seq = 0 AND c.document_id IN ({marks})", part):
            out[doc_id] = list(struct.unpack(f"{len(blob) // 4}f", blob))
    return out


def _batches(ids: list[int], size: int = 500) -> Iterator[list[int]]:
    for i in range(0, len(ids), size):
        yield ids[i:i + size]


def first_chunks(conn: sqlite3.Connection, doc_ids: Sequence[int]) -> dict[int, tuple[int, str]]:
    out: dict[int, tuple[int, str]] = {}
    for part in _batches(list(doc_ids)):
        marks = ",".join("?" * len(part))
        for doc_id, chunk_id, text in conn.execute(
                f"SELECT document_id, id, text FROM chunks WHERE seq = 0 AND document_id IN ({marks})", part):
            out[doc_id] = (chunk_id, text)
    return out


def recent_feed_documents(conn: sqlite3.Connection, doc_ids: Sequence[int], since: str) -> list[int]:
    """Those of these documents a followed source carried recently (published, or first seen by a curated
    source, since `since`)."""
    out: list[int] = []
    for part in _batches(list(doc_ids)):
        marks = ",".join("?" * len(part))
        out += [r[0] for r in conn.execute(
            f"SELECT d.id FROM documents d JOIN document_sources ds ON ds.document_id = d.id "
            f"JOIN sources s ON s.id = ds.source_id WHERE d.id IN ({marks}) GROUP BY d.id "
            "HAVING max(coalesce(d.published_at, d.fetched_at) >= ? "
            "   OR (d.kind = 'paper' AND s.kind <> 'arxiv_rss' AND ds.first_seen_at >= ?))", part + [since, since])]
    return out


def of_kind(conn: sqlite3.Connection, doc_ids: Sequence[int], kind: str) -> list[int]:
    """These documents that are of `kind`, in the given order."""
    keep: set[int] = set()
    for part in _batches(list(doc_ids)):
        marks = ",".join("?" * len(part))
        keep |= {r[0] for r in conn.execute(f"SELECT id FROM documents WHERE kind = ? AND id IN ({marks})",
                                             [kind] + part)}
    return [d for d in doc_ids if d in keep]


# -- which sources carried a document (P4) ----------------------------------------------


def add_document_source(conn: sqlite3.Connection, doc_id: int, source_id: int, upvotes: int | None) -> bool:
    """Returns True the first time this source carries the document."""
    cur = conn.execute("INSERT OR IGNORE INTO document_sources (document_id, source_id, upvotes) VALUES (?, ?, ?)",
                       (doc_id, source_id, upvotes))
    if cur.rowcount == 0 and upvotes is not None:
        conn.execute("UPDATE document_sources SET upvotes = max(coalesce(upvotes, 0), ?) "
                     "WHERE document_id = ? AND source_id = ?", (upvotes, doc_id, source_id))
    return cur.rowcount > 0


def prune_unused_feed_papers(conn: sqlite3.Connection, days: int = 30) -> int:
    """Delete papers that only arXiv's daily lists brought, older than `days`, never used anywhere.

    Used = in a path, in a story or in a search result. `search` can always fetch such a paper again.
    """
    with transaction(conn):
        cur = conn.execute(
            "DELETE FROM documents WHERE id IN ("
            " SELECT d.id FROM documents d WHERE d.kind = 'paper'"
            " AND d.fetched_at < strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?)"
            " AND EXISTS (SELECT 1 FROM document_sources ds JOIN sources s ON s.id = ds.source_id"
            "             WHERE ds.document_id = d.id AND s.kind = 'arxiv_rss')"
            " AND NOT EXISTS (SELECT 1 FROM document_sources ds JOIN sources s ON s.id = ds.source_id"
            "                 WHERE ds.document_id = d.id AND s.kind <> 'arxiv_rss')"
            " AND NOT EXISTS (SELECT 1 FROM path_documents pd WHERE pd.document_id = d.id)"
            " AND NOT EXISTS (SELECT 1 FROM story_documents sd WHERE sd.document_id = d.id)"
            " AND NOT EXISTS (SELECT 1 FROM search_hits h WHERE h.document_id = d.id))",
            (f"-{int(days)} days",))
        return cur.rowcount


# -- search memo ----------------------------------------------------------------


def recent_search(conn: sqlite3.Connection, provider: str, query_key: str, max_age_s: int) -> list[int] | None:
    """Document IDs from an identical search newer than max_age_s, or None."""
    row = conn.execute(
        "SELECT id FROM searches WHERE provider = ? AND query_key = ? "
        "AND searched_at >= strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?) ORDER BY searched_at DESC LIMIT 1",
        (provider, query_key, f"-{int(max_age_s)} seconds"),
    ).fetchone()
    if row is None:
        return None
    return [r[0] for r in conn.execute("SELECT document_id FROM search_hits WHERE search_id = ? ORDER BY rank",
                                       (row[0],))]


def save_search(conn: sqlite3.Connection, provider: str, query_key: str, doc_ids: list[int]) -> None:
    with transaction(conn):
        cur = conn.execute("INSERT INTO searches (provider, query_key, result_count) VALUES (?, ?, ?)",
                           (provider, query_key, len(doc_ids)))
        conn.executemany("INSERT INTO search_hits (search_id, rank, document_id) VALUES (?, ?, ?)",
                         [(cur.lastrowid, i, d) for i, d in enumerate(dict.fromkeys(doc_ids), start=1)])

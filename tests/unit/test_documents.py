"""Phase 2: storing documents, deduplication, path isolation, merges and hybrid retrieval.

Includes the Phase 1 tests that needed the document tables (PROGRESS.md):
isolation between paths, path merge deduplicates documents, and the schema
rejects documents without a source.
"""

from __future__ import annotations

import sqlite3

import pytest

from vectorscout.fetch.adapters.base import SourceDocument
from vectorscout.knowledge.api import KnowledgeAPI
from vectorscout.knowledge.chunking import chunk_text
from vectorscout.knowledge.embeddings import EmbeddingUnavailable
from vectorscout.knowledge.retrieval import fts_query, fuse
from vectorscout.storage.db import Database
from vectorscout.storage.repos import paths
from vectorscout.storage.repos.documents import ChunkHit

from conftest import HashingEmbedder


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "v.db")
    yield database
    database.close()


@pytest.fixture
def kb(db):
    return KnowledgeAPI(db, HashingEmbedder())


def paper(n: int, title: str, abstract: str, **kw) -> SourceDocument:
    return SourceDocument(kind="paper", title=title, url=f"https://arxiv.org/abs/2401.{n:05d}", publisher="arXiv",
                          abstract=abstract, identifiers=[("arxiv", f"2401.{n:05d}")], **kw)


def path(db, name: str) -> int:
    return paths.create(db.conn, name).id


def count(db, sql: str, *args) -> int:
    return db.conn.execute(sql, args).fetchone()[0]


def test_a_document_is_stored_once_with_chunks_index_and_vectors(db, kb):
    p = path(db, "quant")
    res = kb.store_documents([paper(1, "Quantization basics", "Fewer bits per weight.")], p, "search")
    assert res.created == 1 and res.linked == 1 and not res.keyword_only
    assert count(db, "SELECT count(*) FROM chunks") == 1
    assert count(db, "SELECT count(*) FROM chunks_fts WHERE chunks_fts MATCH 'quantization'") == 1
    assert count(db, "SELECT count(*) FROM chunk_vectors") == 1
    assert db.conn.execute("SELECT value FROM app_state WHERE key = 'embedding_model'").fetchone()[0] == "test-hashing"


@pytest.mark.parametrize("duplicate", [
    # same arXiv ID, different URL form and title casing
    SourceDocument(kind="paper", title="QUANTIZATION BASICS", url="https://arxiv.org/pdf/2401.00001v2",
                   publisher="arXiv", abstract="Fewer bits per weight.", identifiers=[("arxiv", "2401.00001")]),
    # same canonical URL, no identifier
    SourceDocument(kind="paper", title="Other", url="http://arxiv.org/abs/2401.00001v1", publisher="arXiv",
                   abstract="x"),
    # same content, different URL (a mirror)
    SourceDocument(kind="paper", title="Quantization basics", url="https://mirror.example/q", publisher="Mirror",
                   abstract="Fewer  bits per weight."),
])
def test_deduplication_by_identifier_url_then_content(db, kb, duplicate):
    p = path(db, "quant")
    kb.store_documents([paper(1, "Quantization basics", "Fewer bits per weight.")], p, "search")
    res = kb.store_documents([duplicate], p, "search")
    assert res.created == 0 and res.linked == 0
    assert count(db, "SELECT count(*) FROM documents") == 1
    assert count(db, "SELECT count(*) FROM chunks") == 1


def test_a_later_source_adds_identifiers_to_the_existing_document(db, kb):
    kb.store_documents([paper(1, "Quantization basics", "Fewer bits.")], None, "search")
    s2 = paper(1, "Quantization basics", "Fewer bits.")
    s2.identifiers = [("arxiv", "2401.00001"), ("doi", "10.1/x"), ("s2", "abc")]
    kb.store_documents([s2], None, "search")
    assert count(db, "SELECT count(*) FROM document_identifiers") == 3


def test_documents_are_isolated_between_paths(db, kb):
    a, b = path(db, "a"), path(db, "b")
    kb.store_documents([paper(1, "Quantization of weights", "Integer weights save memory.")], a, "search")
    kb.store_documents([paper(2, "Retrieval augmented generation", "Retrieve then generate.")], b, "search")
    assert [e.document.title for e in kb.retrieve("quantization", a)] == ["Quantization of weights"]
    assert kb.retrieve("quantization", b) == [] or all(
        e.document.title != "Quantization of weights" for e in kb.retrieve("quantization", b))
    assert kb.document_count(a) == 1 and kb.document_count(b) == 1


def test_documents_are_shared_but_linked_per_path(db, kb):
    a, b = path(db, "a"), path(db, "b")
    kb.store_documents([paper(1, "Shared paper", "About quantization.")], a, "search")
    res = kb.store_documents([paper(1, "Shared paper", "About quantization.")], b, "search")
    assert res.created == 0 and res.linked == 1
    assert count(db, "SELECT count(*) FROM documents") == 1
    assert count(db, "SELECT count(*) FROM path_documents") == 2


def test_path_merge_deduplicates_documents_and_restore_is_exact(db, kb):
    a, b = paths.create(db.conn, "a"), paths.create(db.conn, "b")
    kb.store_documents([paper(1, "One", "x"), paper(2, "Two", "y")], a.id, "search")
    kb.store_documents([paper(2, "Two", "y"), paper(3, "Three", "z")], b.id, "search")
    before = sorted(map(tuple, db.conn.execute("SELECT path_id, document_id, added_by FROM path_documents")))
    merged = paths.merge(db.conn, a, b, "ab")
    assert kb.document_count(merged.id) == 3
    assert count(db, "SELECT count(*) FROM path_documents WHERE path_id = ? AND added_by = 'merge'", merged.id) == 3
    paths.restore(db.conn, merged)
    after = sorted(map(tuple, db.conn.execute("SELECT path_id, document_id, added_by FROM path_documents "
                                              "WHERE path_id IN (?, ?)", (a.id, b.id))))
    assert after == before


def test_schema_rejects_documents_without_a_source(db):
    conn = db.conn
    for url in ("", "not-a-url", "ftp://x"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO documents (kind, title, url, content_hash) VALUES ('paper', 't', ?, 'h')", (url,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO documents (kind, title, content_hash) VALUES ('paper', 't', 'h')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO documents (kind, title, url, content_hash) VALUES ('paper', ' ', 'https://x', 'h')")


def test_storing_is_all_or_nothing(db, kb, monkeypatch):
    from vectorscout.storage.repos import documents as repo

    p = path(db, "p")

    def broken(conn, doc_id, chunks):
        conn.execute("INSERT INTO chunks (document_id, seq, text, char_start, char_end, token_count) "
                     "VALUES (?, 0, 'x', 0, 1, 1)", (doc_id,))
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(repo, "_insert_chunks", broken)
    with pytest.raises(sqlite3.OperationalError):
        kb.store_documents([paper(1, "One", "x")], p, "search")
    for table in ("documents", "document_identifiers", "chunks", "path_documents"):
        assert count(db, f"SELECT count(*) FROM {table}") == 0, table


def test_deleting_a_document_removes_chunks_index_and_vectors(db, kb):
    from vectorscout.storage.repos import documents as repo

    res = kb.store_documents([paper(1, "Quantization basics", "Fewer bits.")], path(db, "p"), "search")
    repo.delete(db.conn, res.ids[0])
    assert count(db, "SELECT count(*) FROM chunks") == 0
    assert count(db, "SELECT count(*) FROM chunks_fts WHERE chunks_fts MATCH 'quantization'") == 0
    assert count(db, "SELECT count(*) FROM chunk_vectors") == 0


def test_without_the_embedding_model_search_falls_back_to_keywords(db):
    class Broken:
        name, dimensions = "broken", 384

        def embed_passages(self, texts):
            raise EmbeddingUnavailable("no model")

        def embed_query(self, text):
            raise EmbeddingUnavailable("no model")

    kb = KnowledgeAPI(db, Broken())
    p = path(db, "p")
    res = kb.store_documents([paper(1, "Quantization basics", "Fewer bits.")], p, "search")
    assert res.keyword_only and count(db, "SELECT count(*) FROM chunk_vectors") == 0
    assert [e.document.title for e in kb.retrieve("quantization", p)] == ["Quantization basics"]
    assert kb.embedding_problem


def test_hybrid_retrieval_ranks_relevant_papers_first_and_one_chunk_per_paper_first(db, kb):
    p = path(db, "p")
    long_body = " ".join(["Quantization reduces precision of weights."] * 120)
    docs = [paper(1, "Weight quantization survey", "Quantization maps weights to low-bit integers."),
            paper(2, "Graph neural networks", "Message passing on graphs."),
            SourceDocument(kind="blog_post", title="A long quantization post", url="https://blog.example/q",
                           publisher="Blog", body_text=long_body)]
    kb.store_documents(docs, p, "search")
    assert count(db, "SELECT count(*) FROM chunks WHERE document_id = 3") > 1
    found = kb.retrieve("weight quantization", p, k=3)
    titles = [e.document.title for e in found]
    assert titles[0] in ("Weight quantization survey", "A long quantization post")
    assert len(set(titles[:2])) == 2, "the best chunk of each document comes before second chunks"
    assert "Graph neural networks" not in titles[:2]


def test_fts_queries_are_safe_and_fusion_rewards_agreement():
    assert fts_query('what is "RAG" (retrieval)?') == '"rag" OR "retrieval"'
    assert fts_query("the") == '"the"'
    assert fts_query("!!!") is None
    kw = [ChunkHit(1, 1, "a", -2.0), ChunkHit(2, 2, "b", -1.0)]
    vec = [ChunkHit(2, 2, "b", 0.1), ChunkHit(3, 3, "c", 0.2)]
    fused = fuse(kw, vec)
    assert fused[0][0].chunk_id == 2, "found by both ranks first"


def test_chunking_keeps_abstracts_whole_and_overlaps_long_text():
    one = chunk_text("A short abstract.", "Title")
    assert len(one) == 1 and one[0].text.startswith("Title\n")
    words = " ".join(f"w{i}" for i in range(1000))
    chunks = chunk_text(words)
    assert len(chunks) > 3
    assert all(c.token_count <= 360 for c in chunks)
    first_end = chunks[0].text.split()[-5:]
    assert all(w in chunks[1].text.split() for w in first_end), "consecutive chunks overlap"

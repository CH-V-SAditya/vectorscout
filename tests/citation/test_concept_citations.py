"""Phase 3 citation tests (PLAN.md §7): every concept has a Wikidata or Wikipedia link, or is
provisional and backed by the documents it was found in."""

from __future__ import annotations

import sqlite3

import pytest

from vectorscout.fetch.adapters.base import SourceDocument
from vectorscout.knowledge.api import KnowledgeAPI
from vectorscout.storage.db import Database
from vectorscout.storage.repos import concepts as repo
from vectorscout.storage.repos import paths

from conftest import HashingEmbedder


@pytest.fixture
def kb(tmp_path):
    db = Database(tmp_path / "v.db")
    kb = KnowledgeAPI(db, HashingEmbedder())
    kb.concepts.ensure_seed()
    yield kb
    db.close()


def test_every_seed_concept_links_to_wikidata_and_most_to_wikipedia(kb):
    conn = kb.db.conn
    rows = conn.execute("SELECT id, wikidata_url, wikipedia_url FROM concepts WHERE status = 'canonical'").fetchall()
    assert len(rows) > 500
    assert all(r["wikidata_url"] == f"https://www.wikidata.org/wiki/{r['id']}" for r in rows)
    with_article = sum(1 for r in rows if r["wikipedia_url"])
    assert with_article / len(rows) > 0.95


def test_the_schema_rejects_concepts_without_a_source(kb):
    conn = kb.db.conn
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO concepts (id, label, status, origin) VALUES ('Q1', 'x', 'canonical', 'seed')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO concepts (id, label, status, origin, wikidata_url) "
                     "VALUES ('Q2', 'x', 'canonical', 'seed', 'https://example.org/Q2')")
    with pytest.raises(sqlite3.IntegrityError):  # a local ID can never pose as a canonical one
        conn.execute("INSERT INTO concepts (id, label, status, origin, wikidata_url) "
                     "VALUES ('vs:x', 'x', 'canonical', 'seed', 'https://www.wikidata.org/wiki/Q3')")
    with pytest.raises(sqlite3.IntegrityError):  # nor a Wikidata ID as a provisional one
        conn.execute("INSERT INTO concepts (id, label, status, origin) VALUES ('Q4', 'x', 'provisional', 'topic')")


def test_provisional_concepts_are_backed_by_the_documents_they_came_from(kb):
    pid = paths.create(kb.db.conn, "p").id
    ids = kb.store_documents([
        SourceDocument(kind="paper", title=f"Paper {i}", url=f"https://arxiv.org/abs/2401.0000{i}", publisher="arXiv",
                       abstract=text, identifiers=[("arxiv", f"2401.0000{i}")])
        for i, text in enumerate([
            "Mixture of Depths (MoD) routes tokens through a transformer to save compute.",
            "Speculative Cascades (SpecCas) mix cascades and speculative decoding for a large language model.",
            "We fine-tune a convolutional neural network with dropout.",
        ])], pid, "search").ids
    kb.link_concepts(ids)
    conn = kb.db.conn
    provisional = [r[0] for r in conn.execute("SELECT id FROM concepts WHERE status = 'provisional'")]
    assert sorted(provisional) == ["vs:mixture-of-depths", "vs:speculative-cascades"]
    assert unbacked_provisional(conn) == []
    for concept_id in provisional:
        docs = kb.documents(kb.documents_mentioning(concept_id))
        assert docs and all(d.url.startswith("https://arxiv.org/abs/") for d in docs.values())


def unbacked_provisional(conn) -> list[str]:
    """Provisional concepts without a single mention: a citation-contract violation."""
    rows = conn.execute("SELECT id FROM concepts WHERE status = 'provisional' AND NOT EXISTS "
                        "(SELECT 1 FROM mentions m WHERE m.concept_id = concepts.id)").fetchall()
    return [r[0] for r in rows]


def test_a_provisional_concept_whose_sources_disappear_is_removed(kb):
    pid = paths.create(kb.db.conn, "p").id
    [doc] = kb.store_documents([SourceDocument(kind="paper", title="MoD", url="https://arxiv.org/abs/2401.00009",
                                               publisher="arXiv", identifiers=[("arxiv", "2401.00009")],
                                               abstract="Mixture of Depths (MoD) routes tokens in a transformer.")],
                               pid, "search").ids
    kb.link_concepts([doc])
    from vectorscout.storage.repos import documents as docs_repo

    docs_repo.delete(kb.db.conn, doc)
    assert unbacked_provisional(kb.db.conn) == ["vs:mixture-of-depths"]
    repo.delete_unbacked_provisional(kb.db.conn)
    assert kb.concepts.get("vs:mixture-of-depths") is None


def test_every_mention_points_at_a_stored_chunk_and_a_live_concept(kb):
    pid = paths.create(kb.db.conn, "p").id
    ids = kb.store_documents([SourceDocument(kind="paper", title="RAG", url="https://arxiv.org/abs/2401.00010",
                                             publisher="arXiv", identifiers=[("arxiv", "2401.00010")],
                                             abstract="Retrieval-augmented generation (RAG) with a large language "
                                                      "model.")], pid, "search").ids
    kb.link_concepts(ids)
    bad = kb.db.conn.execute(
        "SELECT count(*) FROM mentions m LEFT JOIN chunks c ON c.id = m.chunk_id "
        "LEFT JOIN concepts k ON k.id = m.concept_id WHERE c.id IS NULL OR k.id IS NULL OR k.status = 'merged'"
    ).fetchone()[0]
    assert bad == 0

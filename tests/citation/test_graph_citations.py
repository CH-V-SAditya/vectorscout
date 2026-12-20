"""Phase 5 citation contract: every prerequisite link says where it came from and how sure it is.

Runs on the real bundled graph (data/graph.json.gz), installed into a fresh database.
"""

from __future__ import annotations

import sqlite3

import pytest

from vectorscout.knowledge.api import KnowledgeAPI
from vectorscout.storage.db import Database

from conftest import HashingEmbedder


@pytest.fixture(scope="module")
def installed(tmp_path_factory):
    db = Database(tmp_path_factory.mktemp("graph") / "v.db")
    kb = KnowledgeAPI(db, HashingEmbedder())
    kb.graph.ensure()
    yield kb
    db.close()


def test_every_link_has_evidence_with_a_source(installed):
    conn = installed.db.conn
    orphans = conn.execute("SELECT count(*) FROM concept_edges e WHERE NOT EXISTS "
                           "(SELECT 1 FROM edge_evidence v WHERE v.edge_id = e.id)").fetchone()[0]
    assert orphans == 0
    urls = [r[0] for r in conn.execute("SELECT DISTINCT source_url FROM edge_evidence")]
    assert urls and all(u.startswith(("https://www.wikidata.org/wiki/Q", "https://en.wikipedia.org/wiki/"))
                        for u in urls)


def test_every_link_has_a_confidence_and_a_state(installed):
    rows = installed.db.conn.execute("SELECT confidence, status, verified_by FROM concept_edges").fetchall()
    assert rows and all(0 <= c <= 1 for c, _, _ in rows)
    assert all((s == "pending") == (v is None) for _, s, v in rows)


def test_shown_links_point_at_concepts_with_references(installed):
    graph = installed.graph.prerequisites("Q85810444", depth=2, with_evidence=True)  # transformer
    assert graph.edges, "the transformer has prerequisites"
    for edge in graph.edges:
        assert graph.evidence[edge.id]
        for cid in (edge.from_concept, edge.to_concept):
            row = graph.concepts[cid]
            assert row.wikidata_url or row.wikipedia_url


def test_the_schema_rejects_a_link_without_a_source(installed):
    conn = installed.db.conn
    edge = conn.execute("SELECT id FROM concept_edges LIMIT 1").fetchone()[0]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO edge_evidence (edge_id, kind, detail, weight, source_url) "
                     "VALUES (?, 'refd', 'x', 0.1, '')", (edge,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO concept_edges (from_concept, to_concept, type, confidence, status, verified_by) "
                     "VALUES ('Q2539', 'Q197536', 'prerequisite_of', 0.9, 'accepted', NULL)")

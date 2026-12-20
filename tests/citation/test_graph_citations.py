"""Phase 5 citation contract: every prerequisite link says where it came from and how sure it is.

Runs on the real bundled graph (data/graph.json.gz), installed into a fresh database.
"""

from __future__ import annotations

import re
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


def test_ai_proposed_and_researched_links_say_where_they_came_from(tmp_path):
    """Phase 5b: a proposed link cites the model that named it; a researched link cites a source page."""
    from vectorscout.knowledge.graph.store import Proposal

    transformer, attention, gd, dl, ann = "Q85810444", "Q103701642", "Q1199743", "Q197536", "Q192776"
    db = Database(tmp_path / "v.db")
    try:
        kb = KnowledgeAPI(db, HashingEmbedder())
        kb.graph.ensure()
        kb.graph.apply_proposal(Proposal(transformer, True, [(attention, "built on it", ""), (gd, "training", "")],
                                         [(dl, "part of", "field", "")]), "ai:gemini-test")
        page = "https://en.wikipedia.org/wiki/Transformer_(deep_learning)"
        kb.graph.apply_proposal(Proposal(transformer, True, [(ann, "a neural network", page)]), "ai:gemini-test",
                                kind="ai_research")
        conn = db.conn
        rows = conn.execute("SELECT e.id, v.kind, v.source_url FROM concept_edges e JOIN edge_evidence v "
                            "ON v.edge_id = e.id WHERE e.verified_by = 'ai_proposal'").fetchall()
        by_edge: dict[int, set[str]] = {}
        for edge_id, kind, _ in rows:
            by_edge.setdefault(edge_id, set()).add(kind)
        proposed = conn.execute("SELECT count(*) FROM concept_edges WHERE verified_by = 'ai_proposal'").fetchone()[0]
        assert proposed and len(by_edge) == proposed
        assert all(kinds & {"ai_proposal", "ai_research"} for kinds in by_edge.values()), "the AI evidence is kept"
        assert all(url == "ai:gemini-test" for _, kind, url in rows if kind == "ai_proposal")
        assert all(url == page for _, kind, url in rows if kind == "ai_research"), "research cites its page"
    finally:
        db.close()


def _walk(items):
    for item in items:
        yield item
        yield from _walk(item.children)


@pytest.mark.parametrize("line", ["foundation transformer", "jargon transformer", 'core "machine learning"'])
def test_every_concept_on_a_map_cites_where_it_came_from(search_shell, line):
    """Phase 6: each node and term shows its source: a [S#] marker listed in Sources, with a URL."""
    from vectorscout.ai.client import AIUnavailable
    from vectorscout.rendering.citations import cited_ids
    from vectorscout.rendering.model import ItemList

    def no_key(**kwargs):
        raise AIUnavailable("no credentials")

    shell, _ = search_shell(key=False, ai=no_key)
    out = shell.handle(line).steps[0].output
    items = [i for b in out.blocks if isinstance(b, ItemList) for i in _walk(b.items)]
    assert items
    listed = {s.id: s for s in out.sources}
    for item in items:
        markers = re.findall(r"\[S\d+\]", item.body + " ".join(v for _, v in item.fields))
        assert markers, f"{item.label} shows no source"
    assert cited_ids(out) == set(listed), "every listed source is cited and every citation listed"
    assert all(s.url.startswith("https://") for s in listed.values())

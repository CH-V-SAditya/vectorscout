"""Phase 5 unit tests: candidate evidence, scoring, cycles, learning order, importance, the stored graph.

The stored-graph tests swap the bundled evidence for a small hand-made one
over real seed concepts, so every number here is known in advance.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from vectorscout.ai.client import AIClient
from vectorscout.config import Settings
from vectorscout.knowledge.api import KnowledgeAPI
from vectorscout.knowledge.graph import candidates, importance, order, scoring
from vectorscout.knowledge.graph.candidates import ConceptEvidence
from vectorscout.storage.db import Database
from vectorscout.storage.repos import graph as graph_repo
from vectorscout.workflows.graph import CHECK_BATCH, MAX_CHECK_CALLS, GraphWorkflow

from conftest import FakeGemini, HashingEmbedder

ML, DL, ANN, CNN, CONV, BACKPROP = "Q2539", "Q197536", "Q192776", "Q17084460", "Q210857", "Q798503"
TRANSFORMER, ATTENTION, CV, GD = "Q85810444", "Q103701642", "Q844240", "Q1199743"


def url(concept_id: str, kind: str) -> str:
    return f"https://{kind}.example/{concept_id}"


def ev(cid: str, *, links=(), lead=(), year=None, **claims) -> ConceptEvidence:
    return ConceptEvidence(cid, {k: tuple(v) for k, v in claims.items()}, year, frozenset(links), frozenset(lead))


# -- candidates ---------------------------------------------------------------------------------


def test_links_map_through_unique_names_and_the_lead_names_them():
    names = {CNN: ["convolutional neural network", "CNN", "ConvNet"], CONV: ["convolution"],
             ANN: ["artificial neural network", "neural network"], "Q1": ["network"], "Q2": ["network"]}
    targets = candidates.link_targets(names)
    assert "network" not in targets, "a name two concepts share is ambiguous"
    links, lead = candidates.map_links(
        CNN, ["Convolution", "Neural network", "Network", "Convolutional neural network", "Cat"],
        "A CNN is a neural network that learns features through filter optimization.", targets, names)
    assert links == {CONV, ANN}, "self-links, unknown and ambiguous titles are ignored"
    assert lead == {ANN}, "named in the lead (whole words); convolution is linked but not in the lead"


def test_claims_keep_known_targets_and_the_earliest_year():
    entity = {"id": CNN, "claims": {
        "P279": [{"mainsnak": {"datavalue": {"value": {"id": ANN}}}, "rank": "normal"},
                 {"mainsnak": {"datavalue": {"value": {"id": "Q999"}}}, "rank": "normal"},
                 {"mainsnak": {"datavalue": {"value": {"id": DL}}}, "rank": "deprecated"}],
        "P575": [{"mainsnak": {"datavalue": {"value": {"time": "+1989-00-00T00:00:00Z"}}}}],
        "P571": [{"mainsnak": {"datavalue": {"value": {"time": "+1980-00-00T00:00:00Z"}}}}]}}
    claims, year = candidates.claims_from_entity(entity, {ANN, DL, CNN})
    assert claims == {"subclass_of": (ANN,)} and year == 1980


def test_pairs_are_unordered_and_restricted_to_known_concepts():
    evidence = {CNN: ev(CNN, links=[ANN, "Q999"], subclass_of=[ANN]), ANN: ev(ANN, links=[CNN])}
    assert candidates.pairs(evidence) == {tuple(sorted((CNN, ANN)))}


# -- scoring ------------------------------------------------------------------------------------


def test_refd_points_from_the_advanced_concept_to_its_prerequisite():
    # Everything CNN links to also links to ANN; ANN's links rarely refer back to CNN.
    evidence = {
        CNN: ev(CNN, links=[ANN, CONV, BACKPROP]), ANN: ev(ANN, links=[BACKPROP, ML]),
        CONV: ev(CONV, links=[ANN]), BACKPROP: ev(BACKPROP, links=[ANN, ML]), ML: ev(ML, links=[ANN]),
    }
    assert scoring.refd(evidence[CNN], evidence[ANN], evidence) > 0.5
    assert scoring.refd(evidence[ANN], evidence[CNN], evidence) < -0.5


def test_a_subclass_statement_with_a_lead_link_is_accepted():
    evidence = {CNN: ev(CNN, links=[ANN], lead=[ANN], subclass_of=[ANN]), ANN: ev(ANN)}
    scored = scoring.score_pair(evidence[CNN], evidence[ANN], evidence, url)
    assert (scored.pre, scored.post, scored.status) == (ANN, CNN, "accepted")
    assert {s.kind for s in scored.signals} == {"wikidata_subclass", "wikipedia_lead_link"}
    assert all(s.source_url.startswith("https://") for s in scored.signals)


def test_a_lead_link_alone_is_pending_and_a_plain_link_is_nothing():
    evidence = {CNN: ev(CNN, links=[ANN], lead=[ANN]), ANN: ev(ANN)}
    assert scoring.score_pair(evidence[CNN], evidence[ANN], evidence, url).status == "pending"
    evidence = {CNN: ev(CNN, links=[ANN]), ANN: ev(ANN)}
    assert scoring.score_pair(evidence[CNN], evidence[ANN], evidence, url) is None


def test_a_much_newer_concept_is_not_a_prerequisite():
    evidence = {TRANSFORMER: ev(TRANSFORMER, year=2017), ANN: ev(ANN, year=1943, lead=[TRANSFORMER],
                                                                links=[TRANSFORMER])}
    scored = scoring.score_pair(evidence[TRANSFORMER], evidence[ANN], evidence, url)
    assert scored is None or scored.status == "pending", "ANN's lead names transformers, but they came 74 years later"
    assert any(s.kind == "date_order" and s.weight < 0
               for s in scoring.signals(evidence[TRANSFORMER], evidence[ANN], evidence, url))


def test_evidence_both_ways_needs_a_check():
    evidence = {CNN: ev(CNN, links=[ANN], lead=[ANN], uses=[ANN]), ANN: ev(ANN, links=[CNN], lead=[CNN], uses=[CNN])}
    assert scoring.score_pair(evidence[CNN], evidence[ANN], evidence, url).status == "pending"


def test_build_edges_adds_hierarchy_and_related_links_and_demotes_cycles():
    evidence = {
        CNN: ev(CNN, links=[ANN, CONV], lead=[ANN], subclass_of=[ANN]),
        ANN: ev(ANN, links=[CNN], lead=[DL], based_on=[DL]),
        DL: ev(DL, based_on=[CNN]),  # a (wrong) statement closing a cycle, the weakest link
        CONV: ev(CONV, links=[CNN]),
    }
    edges = {(e.from_concept, e.to_concept, e.type): e for e in scoring.build_edges(evidence, url)}
    assert edges[(CNN, ANN, "subclass_of")].status == "accepted"
    assert edges[(ANN, CNN, "prerequisite_of")].status == "accepted"
    related = edges[(min(CNN, CONV), max(CNN, CONV), "related_to")]
    assert related.confidence == scoring.RELATED_CONFIDENCE, "each article links the other"
    cycle = [e for k, e in edges.items() if k[2] == "prerequisite_of"]
    assert {e.status for e in cycle} == {"accepted", "pending"}, "the weakest link of the cycle waits for a check"
    assert edges[(CNN, DL, "prerequisite_of")].status == "pending"
    assert all(e.evidence for e in edges.values()), "every link carries its evidence"


# -- order --------------------------------------------------------------------------------------


def E(pre, post, c=0.8):
    return order.Edge(pre, post, c)


def test_cycles_lose_their_weakest_link():
    kept, dropped = order.break_cycles([E("a", "b", 0.9), E("b", "c", 0.4), E("c", "a", 0.7), E("c", "d", 0.5)])
    assert dropped == [E("b", "c", 0.4)] and order.find_cycle(kept) is None


def test_learning_order_puts_foundations_first_and_the_target_last():
    edges = [E("linear algebra", "ann"), E("calculus", "backprop"), E("backprop", "ann"), E("ann", "cnn"),
             E("convolution", "cnn"), E("linear algebra", "convolution")]
    seq = order.learning_order("cnn", edges)
    assert seq[-1] == "cnn" and set(seq) == {"cnn", "ann", "backprop", "calculus", "convolution", "linear algebra"}
    for e in edges:
        assert seq.index(e.pre) < seq.index(e.post)
    assert seq[0] == "calculus", "the deepest foundation comes first"


def test_learning_order_survives_a_cycle():
    seq = order.learning_order("c", [E("a", "b", 0.9), E("b", "a", 0.3), E("b", "c")])
    assert seq == ["a", "b", "c"]


def test_reduce_drops_links_another_route_covers():
    edges = [E("la", "ann"), E("ann", "cnn"), E("la", "cnn")]
    assert order.reduce(edges) == [E("la", "ann"), E("ann", "cnn")]


def test_depths_count_links_to_the_target():
    assert order.depths("c", [E("a", "b"), E("b", "c"), E("a", "c")]) == {"c": 0, "b": 1, "a": 1}


# -- importance ---------------------------------------------------------------------------------


def test_domain_members_exclude_its_broader_concepts():
    hierarchy = [("cv", "ai"), ("detection", "cv"), ("yolo", "detection"), ("segmentation", "cv")]
    assert importance.members("cv", hierarchy, ["cnn", "ai"]) == {"detection", "yolo", "segmentation", "cnn"}


def test_importance_ranks_foundations_and_use():
    member_ids = {"cnn", "detection", "segmentation", "yolo", "optical flow"}
    prereqs = [E("cnn", "detection"), E("cnn", "segmentation"), E("detection", "yolo")]
    ranked = importance.rank("cv", member_ids, prereqs, {"detection"}, {"cnn": 9, "yolo": 30, "optical flow": 1},
                             {"cnn": 3})
    assert ranked[0].concept_id == "cnn" and ranked[0].dependents == 3
    assert {r.concept_id for r in ranked[-2:]} == {"segmentation", "optical flow"}
    assert [r.concept_id for r in ranked].index("detection") < [r.concept_id for r in ranked].index("segmentation")


# -- the stored graph ---------------------------------------------------------------------------

BUNDLE = {
    CNN: ev(CNN, links=[ANN, CONV, BACKPROP], lead=[ANN, CONV], subclass_of=[ANN], year=1989),
    ANN: ev(ANN, links=[BACKPROP, ML, DL], lead=[ML], subclass_of=[ML], year=1943),
    BACKPROP: ev(BACKPROP, links=[ANN, GD], lead=[GD], year=1970),
    CONV: ev(CONV, links=[CNN]),
    GD: ev(GD, links=[ML], year=1847),
    ML: ev(ML, links=[ANN], has_part=[DL]),
    DL: ev(DL, links=[ANN, ML], lead=[ANN], subclass_of=[ML]),
    CV: ev(CV, links=[CNN, ML], lead=[ML], part_of=[ML]),
}


@pytest.fixture
def bundle(monkeypatch):
    data = dict(BUNDLE)
    monkeypatch.setattr(candidates, "load_bundle", lambda: ("2026-12-20", dict(data)))
    return data


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "v.db")
    yield database
    database.close()


@pytest.fixture
def kb(db, bundle):
    return KnowledgeAPI(db, HashingEmbedder())


def test_installed_graph_has_evidence_for_every_link(kb, db):
    assert kb.graph.ensure() > 0
    rows = db.conn.execute("SELECT e.id, e.confidence, count(v.edge_id) FROM concept_edges e "
                           "LEFT JOIN edge_evidence v ON v.edge_id = e.id GROUP BY e.id").fetchall()
    assert rows and all(0 <= r[1] <= 1 and r[2] >= 1 for r in rows)
    assert kb.graph.ensure() == 0, "installed once"


def test_prerequisites_read_in_learning_order(kb):
    graph = kb.graph.prerequisites(CNN, depth=2, with_evidence=True)
    assert graph.order[-1] == CNN and ANN in graph.order
    assert graph.order.index(ANN) < graph.order.index(CNN)
    assert ANN in graph.prerequisites_of(CNN)
    assert all(graph.evidence[e.id] for e in graph.edges)
    assert [c.id for c in kb.graph.learning_order(graph)] == graph.order


def test_a_newer_bundle_keeps_decided_links(kb, db, bundle, monkeypatch):
    kb.graph.ensure()
    pair = kb.graph.pending_pairs(CNN)[0]
    kb.graph.apply_check(pair, pair.pre.id, "gemini-test")
    monkeypatch.setattr(candidates, "load_bundle", lambda: ("2027-01-01", dict(bundle)))
    kb2 = KnowledgeAPI(db, HashingEmbedder())
    kb2.graph.ensure()
    row = db.conn.execute("SELECT status, verified_by FROM concept_edges WHERE id = ?", (pair.edge_id,)).fetchone()
    assert tuple(row) == ("accepted", "ai_check")
    assert graph_repo.count(db.conn, "prerequisite_of") == graph_repo.count(kb.db.conn, "prerequisite_of")


def test_an_ai_answer_can_reverse_or_reject_a_link(kb, db):
    kb.graph.ensure()
    pairs = kb.graph.pending_pairs(CNN)
    assert pairs, "the lead-only link CONV → CNN is uncertain"
    conv = next(p for p in pairs if CONV in (p.pre.id, p.post.id))
    kb.graph.apply_check(conv, CNN, "gemini-test")  # the model says: CNN first (wrong, but recorded as asked)
    row = db.conn.execute("SELECT from_concept, to_concept, status FROM concept_edges WHERE id = ?",
                          (conv.edge_id,)).fetchone()
    assert tuple(row) == (CNN, CONV, "accepted")
    kinds = {r[0] for r in db.conn.execute("SELECT kind FROM edge_evidence WHERE edge_id = ?", (conv.edge_id,))}
    assert kinds == {"ai_check"}, "evidence for the other direction no longer applies"
    assert kb.graph.cached_check(conv.key) == {"first": CNN}


def test_relations_group_neighbours(kb):
    rel = kb.graph.relations(ANN)
    assert ML in rel["prerequisites"] and CNN in rel["parts"]


def test_core_concepts_rank_a_domain(kb, db):
    ranked = kb.graph.core_concepts(ML, n=3)
    ids = [r.concept_id for r in ranked]
    assert ML not in ids and ids, "the domain itself is not one of its key concepts"
    stored = kb.graph.stored_importance(ML)
    assert [r.concept_id for r in stored][:3] == ids


# -- the workflow (AI checks) ------------------------------------------------------------------


def verdicts(n: int, first: str = "A") -> dict:
    return {"verdicts": [{"item": i, "first": first} for i in range(1, n + 1)]}


def test_uncertain_links_are_checked_in_one_batch_and_remembered(kb, db):
    kb.graph.ensure()
    n = len(kb.graph.pending_pairs(CNN))
    fake = FakeGemini([verdicts(n)])
    flow = GraphWorkflow(kb, None, AIClient(Settings(home=None, gemini_api_key="k"), create=fake))
    report = flow.prerequisites(CNN)
    assert report.checked == n and len(fake.calls) == 1 and report.graph.pending == 0
    assert "A: convolution" in fake.calls[0]["contents"] or "B: convolution" in fake.calls[0]["contents"]
    assert flow.prerequisites(CNN).checked == 0 and len(fake.calls) == 1, "never asked twice"


def test_without_ai_only_structural_links_show(kb):
    report = GraphWorkflow(kb, None, AIClient(Settings(home=None))).prerequisites(CNN)
    assert report.checked == 0 and report.graph.pending > 0 and report.problems == []
    assert all(e.status == "accepted" for e in report.graph.edges)


def test_checks_are_capped_per_concept(kb, db, monkeypatch):
    kb.graph.ensure()
    one = kb.graph.pending_pairs(CNN)[0]
    many = [replace(one, edge_id=10_000 + i, key=f"k{i}") for i in range(CHECK_BATCH * 4)]  # 4 batches' worth
    monkeypatch.setattr(kb.graph, "pending_pairs", lambda *a, **k: many)
    fake = FakeGemini([verdicts(CHECK_BATCH, "neither")] * 4)
    GraphWorkflow(kb, None, AIClient(Settings(home=None, gemini_api_key="k"), create=fake)).prerequisites(CNN)
    assert len(fake.calls) == MAX_CHECK_CALLS == 3, "at most three calls a run"

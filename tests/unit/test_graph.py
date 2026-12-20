"""Phase 5 unit tests: candidate evidence, scoring, cycles, learning order, importance, the stored graph.

The stored-graph tests swap the bundled evidence for a small hand-made one
over real seed concepts, so every number here is known in advance.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from vectorscout.ai.client import AIClient
from vectorscout.ai.templates import TEMPLATES, template_for
from vectorscout.config import Settings
from vectorscout.knowledge.api import KnowledgeAPI
from vectorscout.knowledge.graph import candidates, importance, order, scoring
from vectorscout.knowledge.graph.candidates import ConceptEvidence
from vectorscout.knowledge.graph.store import PROPOSAL_CONFIDENCE, Proposal
from vectorscout.knowledge.retrieval import Evidence
from vectorscout.storage.db import Database
from vectorscout.storage.repos import graph as graph_repo
from vectorscout.storage.repos.documents import DocumentRow
from vectorscout.workflows.graph import CHECK_BATCH, MAX_CHECK_CALLS, GraphWorkflow

from conftest import FakeGemini, HashingEmbedder, calls_for, graph_answer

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
    assert 0 < related.confidence <= 1 and "link each other" in related.evidence[0].detail
    cycle = [e for k, e in edges.items() if k[2] == "prerequisite_of"]
    assert {e.status for e in cycle} == {"accepted", "pending"}, "the weakest link of the cycle waits for a check"
    assert edges[(CNN, DL, "prerequisite_of")].status == "pending"
    assert all(e.evidence for e in edges.values()), "every link carries its evidence"


# -- order --------------------------------------------------------------------------------------


def E(pre, post, c=0.8):
    return order.Edge(pre, post, c)


def test_related_links_keep_only_each_concepts_closest_mutual_links():
    mutual = {"a": [(0.9, "b"), (0.5, "c"), (0.1, "d")], "b": [(0.9, "a")], "c": [(0.5, "a")],
              "d": [(0.1, "a"), (0.8, "e"), (0.7, "f")], "e": [(0.8, "d")], "f": [(0.7, "d")]}
    pairs = {(e.from_concept, e.to_concept) for e in scoring._related(mutual, None, url)}
    assert pairs == {("a", "b"), ("a", "c"), ("d", "e"), ("d", "f")}, "a–d is neither side's closest two"
    assert {(e.from_concept, e.to_concept) for e in scoring._related(mutual, {"d"}, url)} == {("d", "e"), ("d", "f")}


def test_wlm_is_zero_without_shared_in_links_and_one_for_identical():
    index = {"a": frozenset({"x", "y"}), "b": frozenset({"x", "y"}), "c": frozenset({"z"})}
    assert scoring.wlm("a", "c", index, 100) == 0.0
    assert scoring.wlm("a", "b", index, 100) == pytest.approx(1.0)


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
    fake = FakeGemini([graph_answer(known=False), verdicts(n), graph_answer(known=False)])
    flow = GraphWorkflow(kb, None, AIClient(Settings(home=None, gemini_api_key="k"), create=fake))
    report = flow.prerequisites(CNN)
    checks = calls_for(fake, "prereq")
    assert report.checked == n and len(checks) == 1 and report.graph.pending == 0
    assert "A: convolution" in checks[0]["contents"] or "B: convolution" in checks[0]["contents"]
    assert flow.prerequisites(CNN).checked == 0 and len(calls_for(fake, "prereq")) == 1, "never asked twice"


def test_without_ai_only_structural_links_show(kb):
    report = GraphWorkflow(kb, None, AIClient(Settings(home=None))).prerequisites(CNN)
    assert report.checked == 0 and report.graph.pending > 0 and report.problems == []
    assert all(e.status == "accepted" for e in report.graph.edges)


def test_checks_are_capped_per_concept(kb, db, monkeypatch):
    kb.graph.ensure()
    one = kb.graph.pending_pairs(CNN)[0]
    many = [replace(one, edge_id=10_000 + i, key=f"k{i}") for i in range(CHECK_BATCH * 4)]  # 4 batches' worth
    monkeypatch.setattr(kb.graph, "pending_pairs", lambda *a, **k: many)
    fake = FakeGemini([graph_answer(known=False), *[verdicts(CHECK_BATCH, "neither")] * 4])
    GraphWorkflow(kb, None, AIClient(Settings(home=None, gemini_api_key="k"), create=fake)).prerequisites(CNN)
    assert len(calls_for(fake, "prereq")) == MAX_CHECK_CALLS == 3, "at most three calls a run"


# -- Phase 5b: AI-proposed links ----------------------------------------------------------------


def links(*entries) -> dict:
    """A `links` answer: entries of (known, [foundation names], [(related name, relation)])."""
    return {"concepts": [{"item": i, "known": known,
                          "foundations": [{"name": n, "why": "needed"} for n in pre],
                          "related": [{"name": n, "relation": r, "why": "close"} for n, r in rel]}
                         for i, (known, pre, rel) in enumerate(entries, 1)]}


def proposal(concept, pre=(), rel=()) -> Proposal:
    return Proposal(concept, True, [(p, "needed", "") for p in pre], [(r, "used with", "close", "") for r in rel])


def edge_row(db, pre, post, type_="prerequisite_of"):
    return graph_repo.edge(db.conn, pre, post, type_)


def kinds_of(db, edge_id) -> set[str]:
    return {r[0] for r in db.conn.execute("SELECT kind FROM edge_evidence WHERE edge_id = ?", (edge_id,))}


def test_a_proposal_that_agrees_with_structure_accepts_the_link(kb, db):
    kb.graph.ensure()
    assert edge_row(db, CONV, CNN).status == "pending"
    result = kb.graph.apply_proposal(proposal(CNN, [CONV]), "ai:gemini-test")
    row = edge_row(db, CONV, CNN)
    assert result.agreed == 1 and (row.status, row.verified_by) == ("accepted", "ai_proposal")
    assert {"ai_proposal", "wikipedia_lead_link"} <= kinds_of(db, row.id), "both kinds of evidence are kept"


def test_a_prerequisite_only_the_model_names_is_added_with_lower_confidence(kb, db):
    kb.graph.ensure()
    assert graph_repo.linked(db.conn, GD, CNN) == []
    assert kb.graph.apply_proposal(proposal(CNN, [GD]), "ai:gemini-test").added == 1
    row = edge_row(db, GD, CNN)
    assert (row.status, row.verified_by, row.confidence) == ("accepted", "ai_proposal", PROPOSAL_CONFIDENCE)
    assert kb.graph.evidence([row.id])[row.id][0].source_url == "ai:gemini-test"
    kb.graph.apply_proposal(proposal(CNN, [GD]), "ai:gemini-test", alone="pending")
    assert edge_row(db, GD, CNN).status == "accepted", "applying again changes nothing"


def test_the_model_decides_the_direction_structure_guessed_wrong(kb, db):
    kb.graph.ensure()
    assert edge_row(db, ANN, CNN).status == "accepted"
    result = kb.graph.apply_proposal(proposal(ANN, [CNN]), "ai:gemini-test")  # "CNN before ANN": wrong, but asked
    row = edge_row(db, CNN, ANN)
    assert result.reversed == 1 and edge_row(db, ANN, CNN) is None
    assert (row.status, row.verified_by) == ("accepted", "ai_proposal")
    assert kinds_of(db, row.id) == {"ai_proposal"}, "evidence for the other direction no longer applies"


def test_links_decided_by_the_check_are_never_overruled(kb, db):
    kb.graph.ensure()
    pair = next(p for p in kb.graph.pending_pairs(CNN) if CONV in (p.pre.id, p.post.id))
    kb.graph.apply_check(pair, None, "gemini-test")  # neither needs the other
    kb.graph.apply_proposal(proposal(CNN, [CONV]), "ai:gemini-test")
    row = db.conn.execute("SELECT status, verified_by FROM concept_edges WHERE id = ?", (pair.edge_id,)).fetchone()
    assert tuple(row) == ("rejected", "ai_check")


def test_related_concepts_become_related_links_once(kb, db):
    kb.graph.ensure()
    assert graph_repo.linked(db.conn, CNN, DL) == []
    assert kb.graph.apply_proposal(proposal(CNN, rel=[DL]), "ai:gemini-test").related == 1
    a, b = sorted((CNN, DL))
    row = edge_row(db, a, b, "related_to")
    assert (row.status, row.verified_by) == ("accepted", "ai_proposal")
    assert kb.graph.apply_proposal(proposal(DL, rel=[CNN]), "ai:gemini-test").related == 0
    assert kb.graph.apply_proposal(proposal(CNN, rel=[ANN]), "ai:gemini-test").related == 0, \
        "concepts already linked another way get no extra link"


def test_a_newer_bundle_keeps_proposed_links(kb, db, bundle, monkeypatch):
    kb.graph.ensure()
    kb.graph.apply_proposal(proposal(CNN, [GD, CONV]), "ai:gemini-test")
    monkeypatch.setattr(candidates, "load_bundle", lambda: ("2027-01-01", dict(bundle)))
    KnowledgeAPI(db, HashingEmbedder()).graph.ensure()
    assert edge_row(db, GD, CNN).verified_by == "ai_proposal"
    assert edge_row(db, CONV, CNN).verified_by == "ai_proposal"


def test_names_resolve_through_the_dictionary_but_never_to_the_concept_itself(kb):
    assert kb.graph.resolve_name("Gradient Descent", CNN) == GD
    assert kb.graph.resolve_name("convolutional neural networks", CNN) is None
    assert kb.graph.resolve_name("a thing nobody has named", CNN) is None


def test_the_workflow_proposes_for_the_concept_and_its_prerequisites_once(kb, db, monkeypatch):
    kb.graph.ensure()
    direct = kb.graph.prerequisites(CNN, 1).prerequisites_of(CNN)
    fake = FakeGemini([links((True, ["gradient descent", "quantum widgets"], [("deep learning", "used with")]),
                             *[(True, [], [])] * len(direct)),
                       *[graph_answer()] * 10])
    flow = GraphWorkflow(kb, None, AIClient(Settings(home=None, gemini_api_key="k"), create=fake))
    report = flow.prerequisites(CNN, all_links=True)
    asked = calls_for(fake, "links")
    assert len(asked) == 1 and report.proposed == 1 + len(direct)
    assert asked[0]["contents"].index("convolutional neural network") < asked[0]["contents"].index(
        "artificial neural network"), "the concept first, then its direct prerequisites"
    assert GD in report.graph.prerequisites_of(CNN)
    stored = kb.graph.cached_proposal(CNN, "links", template_for("links").version)
    assert stored.unresolved == [("quantum widgets", "foundation")] and stored.foundations[0][0] == GD
    flow.prerequisites(CNN)
    asked = calls_for(fake, "links")
    assert len(asked) == 2 and "1. gradient descent" in asked[1]["contents"]
    assert "convolutional neural network" not in asked[1]["contents"], "only the prerequisite added since"
    flow.prerequisites(CNN)
    assert len(calls_for(fake, "links")) == 2, "answers are kept; the same concepts are not asked again"
    monkeypatch.setitem(TEMPLATES, "links", replace(TEMPLATES["links"], version=99))
    flow.prerequisites(CNN)
    assert len(calls_for(fake, "links")) == 3, "a new template version asks again"


def test_an_unknown_concept_without_evidence_keeps_its_structural_graph(kb):
    fake = FakeGemini([graph_answer(known=False), *[graph_answer()] * 3])
    flow = GraphWorkflow(kb, None, AIClient(Settings(home=None, gemini_api_key="k"), create=fake))
    report = flow.prerequisites(CNN, all_links=True)
    assert report.researched == 0 and calls_for(fake, "links_sourced") == [] and report.problems == []
    assert ANN in report.graph.prerequisites_of(CNN)


def test_an_unknown_concept_is_researched_from_sources_and_uncited_items_dropped(kb, db, monkeypatch):
    page = "https://en.wikipedia.org/wiki/Convolutional_neural_network"
    doc = DocumentRow(-1, "encyclopedia", "CNN (Wikipedia)", page, "Wikipedia", [], None, None, {})
    sourced = {"foundations": [{"name": "gradient descent", "why": "training", "sources": ["S1"]},
                               {"name": "deep learning", "why": "uncited", "sources": ["S7"]}],
               "related": [{"name": "computer vision", "relation": "applied in", "why": "use", "sources": []}]}
    fake = FakeGemini([graph_answer(known=False), sourced, *[graph_answer()] * 5])
    flow = GraphWorkflow(kb, None, AIClient(Settings(home=None, gemini_api_key="k"), create=fake))
    monkeypatch.setattr(flow, "_research_evidence", lambda row, report: [Evidence(doc, -1, "A CNN ...", 0, True)])
    report = flow.prerequisites(CNN)
    assert report.problems == []
    sourced_calls = calls_for(fake, "links_sourced")
    assert report.researched == len(sourced_calls) >= 1, "CNN and its unknown prerequisites, CNN first"
    assert "convolutional neural network" in sourced_calls[0]["contents"]
    row = edge_row(db, GD, CNN)
    assert row.status == "accepted"
    assert [(e.kind, e.source_url) for e in kb.graph.evidence([row.id])[row.id]] == [("ai_research", page)]
    assert edge_row(db, DL, CNN) is None and not graph_repo.linked(db.conn, CNN, CV), "uncited: not stored"
    flow.prerequisites(CNN)
    assert len(calls_for(fake, "links_sourced")) == len(sourced_calls), "researched once"


def test_article_titles_with_a_qualifier_resolve(kb):
    assert kb.graph.resolve_name("Convolutional neural network (deep learning architecture)", ANN) == CNN
    assert kb.graph.resolve_name("Gradient descent (optimization)", CNN) == GD


def test_a_proposed_concept_is_not_checked_again(kb):
    kb.graph.ensure()
    assert kb.graph.pending_pairs(CNN), "structure left uncertain links into CNN"
    fake = FakeGemini([graph_answer(), *[graph_answer()] * 3])
    report = GraphWorkflow(kb, None, AIClient(Settings(home=None, gemini_api_key="k"), create=fake)).prerequisites(CNN)
    assert report.proposed and calls_for(fake, "prereq") == [], "the proposal already decided CNN's foundations"
    assert report.graph.pending > 0, "the guesses it left out stay unshown"


def test_calling_a_pair_related_settles_an_uncertain_prerequisite_guess(kb, db):
    kb.graph.ensure()
    guess = edge_row(db, CONV, CNN)
    assert guess.status == "pending"
    assert kb.graph.apply_proposal(proposal(CNN, rel=[CONV]), "ai:gemini-test").related == 1
    assert (edge_row(db, CONV, CNN).status, edge_row(db, CONV, CNN).verified_by) == ("rejected", "ai_proposal")
    assert edge_row(db, *sorted((CNN, CONV)), "related_to").status == "accepted"
    assert edge_row(db, ANN, CNN).status == "accepted", "an accepted prerequisite is not touched by 'related'"


def test_a_foundation_answer_outweighs_a_related_answer_from_the_other_side(kb, db):
    kb.graph.ensure()
    kb.graph.apply_proposal(proposal(CNN, rel=[CONV]), "ai:gemini-test")  # from CNN: "related"
    kb.graph.apply_proposal(proposal(CNN, [CONV]), "ai:gemini-test")  # later: "convolution first"
    assert (edge_row(db, CONV, CNN).status, edge_row(db, CONV, CNN).verified_by) == ("accepted", "ai_proposal")


def test_a_proposal_hides_structural_related_links_it_does_not_name(kb, db):
    kb.graph.ensure()
    structural = graph_repo.edge(db.conn, *sorted((ANN, BACKPROP)), "related_to")
    assert structural is not None and structural.verified_by == "structure"
    result = kb.graph.apply_proposal(proposal(ANN, rel=[CV]), "ai:gemini-test")
    assert result.hidden == 1 and result.related == 1
    shown = {e.from_concept if e.to_concept == ANN else e.to_concept
             for e in graph_repo.edges_touching(db.conn, ANN, ("related_to",))}
    assert shown == {CV}
    kb.graph.apply_proposal(proposal(BACKPROP, rel=[ANN]), "ai:gemini-test")
    assert graph_repo.edge(db.conn, *sorted((ANN, BACKPROP)), "related_to").status == "accepted", \
        "the other concept's proposal can name it again"


# -- the confirmed view (PLAN.md Phase 5b step 6) -----------------------------------------------------


def prop(concept: str, *foundations: str, related: tuple[str, ...] = ()) -> Proposal:
    return Proposal(concept, True, [(f, "needed", "") for f in foundations],
                    [(r, "used with", "same area", "") for r in related])


def test_is_confirmed_needs_the_model_and_a_second_source():
    from vectorscout.knowledge.graph.store import SECOND_RESEARCH, SECOND_STRUCTURE, is_confirmed

    assert is_confirmed({"ai_proposal", "ai_research"}, "ai_proposal", SECOND_RESEARCH)
    assert not is_confirmed({"ai_proposal", "wikidata_subclass"}, "ai_proposal", SECOND_RESEARCH), \
        "with search on, structure is not the second source (measured 0.90 against 0.93–0.96)"
    assert is_confirmed({"ai_proposal", "wikidata_subclass"}, "ai_proposal", SECOND_STRUCTURE)
    assert not is_confirmed({"ai_research", "wikidata_subclass"}, "ai_proposal", SECOND_STRUCTURE), \
        "research and structure without the model's own answer: 0.23 precise"
    assert not is_confirmed({"ai_proposal", "ai_check"}, "ai_check", SECOND_STRUCTURE)
    assert is_confirmed(set(), "user", SECOND_RESEARCH), "the user's own word"


def test_research_agreeing_with_an_accepted_proposal_is_recorded(kb, db):
    kb.graph.ensure()
    kb.graph.apply_proposal(prop(CNN, GD), "ai:m")
    row = edge_row(db, GD, CNN)
    assert kinds_of(db, row.id) == {"ai_proposal"}
    kb.graph.apply_proposal(prop(CNN, GD), "ai:m", kind="ai_research")
    assert kinds_of(db, row.id) == {"ai_proposal", "ai_research"}
    assert edge_row(db, GD, CNN).verified_by == "ai_proposal", "status unchanged; only the evidence is added"


def test_the_default_view_shows_only_confirmed_links_and_counts_the_rest(kb):
    kb.graph.ensure()
    kb.graph.apply_proposal(prop(CNN, GD, DL), "ai:m")
    kb.graph.apply_proposal(prop(CNN, GD), "ai:m", kind="ai_research")
    full = kb.graph.prerequisites(CNN, 1)
    view = kb.graph.prerequisites(CNN, 1, confirmed_only=True)
    assert view.prerequisites_of(CNN) == [GD] and view.confirmed == {view.edges[0].id}
    assert set(full.prerequisites_of(CNN)) >= {GD, DL, ANN} and view.suggested == len(full.edges) - 1


def test_a_related_note_is_not_support_for_a_prerequisite(kb, db):
    """The bug the evaluation found: the model's "related, not a foundation" note settled a pending guess, and
    research later naming the link counted as two sources agreeing (precision 0.92 instead of 0.95)."""
    kb.graph.ensure()
    guess = next(p for p in kb.graph.pending_pairs(CNN, 1))
    pre = guess.pre.id
    kb.graph.apply_proposal(prop(CNN, related=(pre,)), "ai:m")
    kb.graph.apply_proposal(prop(CNN, pre), "ai:m", kind="ai_research")
    row = edge_row(db, pre, CNN)
    assert row.status == "accepted" and {"ai_proposal", "ai_research"} <= kinds_of(db, row.id)
    view = kb.graph.prerequisites(CNN, 1, confirmed_only=True)
    assert pre not in view.prerequisites_of(CNN)


def test_without_ai_the_structure_is_shown_and_nothing_is_marked_confirmed(kb):
    report = GraphWorkflow(kb, None, None).prerequisites(CNN)
    assert ANN in report.graph.prerequisites_of(CNN) and report.graph.confirmed == set()


def test_with_ai_the_default_view_is_strict_and_all_links_on_request(kb):
    kb.graph.ensure()
    direct = kb.graph.prerequisites(CNN, 1).prerequisites_of(CNN)
    fake = FakeGemini([links((True, ["gradient descent"], []), *[(True, [], [])] * len(direct)),
                       *[graph_answer()] * 10])
    flow = GraphWorkflow(kb, None, AIClient(Settings(home=None, gemini_api_key="k"), create=fake))
    strict = flow.prerequisites(CNN)
    assert GD not in strict.graph.prerequisites_of(CNN), "the model alone (no structure, no search): suggested"
    assert ANN in strict.graph.prerequisites_of(CNN) or strict.graph.suggested > 0
    every = flow.prerequisites(CNN, all_links=True)
    assert GD in every.graph.prerequisites_of(CNN)

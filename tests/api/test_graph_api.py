"""Phase 5 API tests: a concept outside the bundled graph, built from recorded Wikidata and Wikipedia replies.

Recordings (real responses, saved 2026-12-20): the Wikidata statements of
"Kolmogorov–Arnold network" (Q136697096) and the links and lead of its
Wikipedia article (lead trimmed to two sentences). The concept is in the
bundled dictionary, so the tests take it out of the bundled graph first.
No test here sends a network request.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

import httpx
import pytest

from vectorscout.ai.client import AIClient
from vectorscout.ai.templates import template_for
from vectorscout.config import Settings
from vectorscout.fetch.adapters import wikidata, wikipedia
from vectorscout.fetch.http import HttpClient
from vectorscout.fetch.limiter import HostLimiter
from vectorscout.fetch.pipeline import FetchPipeline, limit_intervals
from vectorscout.knowledge.api import KnowledgeAPI
from vectorscout.knowledge.graph import candidates
from vectorscout.storage.db import Database
from vectorscout.storage.repos import fetch_state
from vectorscout.storage.repos import graph as graph_repo
from vectorscout.workflows.graph import GraphWorkflow

from conftest import FakeClaude, FakeGemini, FakeWeb, HashingEmbedder, calls_for, graph_answer, recording

KAN, ANN, MLP, ACTIVATION = "Q136697096", "Q192776", "Q2991667", "Q4677469"
GD = "Q1199743"
REAL_BUNDLE = candidates.load_bundle


@pytest.fixture
def without_kan(monkeypatch):
    version, evidence = REAL_BUNDLE()
    evidence.pop(KAN)
    evidence = {k: v for k, v in evidence.items()}
    for cid, ev in list(evidence.items()):
        if KAN in ev.links or any(KAN in t for t in ev.claims.values()):
            evidence[cid] = candidates.ConceptEvidence(
                cid, {r: tuple(x for x in t if x != KAN) for r, t in ev.claims.items()}, ev.year,
                ev.links - {KAN}, ev.lead - {KAN})
    monkeypatch.setattr(candidates, "load_bundle", lambda: (version, dict(evidence)))


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "v.db")
    yield database
    database.close()


@pytest.fixture
def kb(db, without_kan):
    return KnowledgeAPI(db, HashingEmbedder())


@pytest.fixture
def pipeline(db, clock):
    made = []

    def make(web: FakeWeb) -> FetchPipeline:
        limiter = HostLimiter(db.path, clock_ms=clock, sleep=clock.sleep, jitter_ms=lambda: 0,
                              intervals=limit_intervals(None))
        http = HttpClient(limiter, transport=web.transport, log=lambda **kw: fetch_state.log_fetch(limiter.conn, **kw))
        pipe = FetchPipeline(http, db, now=lambda: datetime(2026, 12, 21, 12, tzinfo=UTC))
        made.append(pipe)
        return pipe

    yield make
    for pipe in made:
        pipe.close()


def kan_web(web: FakeWeb) -> FakeWeb:
    web.add(wikidata.API_URL, lambda req: httpx.Response(200, text=recording("wikidata_claims_kan.json")))
    web.add(wikipedia.API_URL, lambda req: httpx.Response(200, text=recording("wikipedia_links_kan.json")))
    return web


def test_recordings_parse():
    entity = wikidata.parse_claims(recording("wikidata_claims_kan.json"))[KAN]
    claims, year = candidates.claims_from_entity(entity, {ANN, KAN})
    assert claims == {"subclass_of": (ANN,)} and year is None
    titles, intro, cont = wikipedia.parse_links(recording("wikipedia_links_kan.json"))
    assert "Multilayer perceptron" in titles and cont is None
    assert intro.startswith("Kolmogorov–Arnold Networks (KANs) are a type of artificial neural network")


def test_a_concept_outside_the_bundle_is_built_once_from_two_requests(kb, pipeline, web):
    flow = GraphWorkflow(kb, pipeline(kan_web(web)), None)
    assert kb.graph.needs_build(KAN)
    report = flow.prerequisites(KAN)
    assert report.built_online and report.links_added > 0
    assert [r.url.host for r in web.requests] == [wikidata.HOST, wikipedia.HOST]
    graph = report.graph
    assert ANN in graph.prerequisites_of(KAN), "subclass of ANN, named in the lead"
    assert all(graph.evidence[e.id] for e in graph.edges)
    assert graph.pending > 0, "MLPs and activation functions are named in the lead: uncertain until checked"

    again = flow.prerequisites(KAN)
    assert not again.built_online and len(web.requests) == 2, "built once"


def verdicts(kwargs) -> dict:
    """Every numbered pair in the prompt: "A" first."""
    n = len(re.findall(r"^\d+\. A: ", kwargs["contents"], flags=re.M))
    return {"verdicts": [{"item": i, "first": "A"} for i in range(1, n + 1)]}


def test_the_ai_checks_the_new_concepts_uncertain_links_level_by_level(kb, pipeline, web):
    flow = GraphWorkflow(kb, pipeline(kan_web(web)), None)
    flow.prerequisites(KAN)
    first_level = kb.graph.pending_pairs(KAN)
    assert {p.post.id for p in first_level} <= {KAN, ANN}
    fake = FakeGemini([graph_answer(known=False), *[graph_answer(first="A")] * 8])
    flow.ai = AIClient(Settings(home=None, gemini_api_key="k"), create=fake)
    report = flow.prerequisites(KAN, all_links=True)
    assert report.researched >= 1, "the model did not know KAN: researched from its Wikipedia lead"
    checks = calls_for(fake, "prereq")
    assert len(checks) == 2, "the links into KAN, then the links into the prerequisites just accepted"
    assert "multilayer perceptron" in checks[0]["contents"].lower()
    assert report.checked >= len(first_level) and report.problems == []
    assert MLP in report.graph.prerequisites_of(KAN)


def test_a_failed_build_is_reported_and_not_retried(kb, pipeline, web):
    web.add(wikidata.API_URL, httpx.Response(500, text="oops"))
    flow = GraphWorkflow(kb, pipeline(web), None)
    report = flow.prerequisites(KAN)
    assert report.problems and not report.built_online
    assert not kb.graph.needs_build(KAN)


def test_proposals_through_claude_add_what_structure_missed(kb, pipeline, web):
    """Phase 5b through the Claude backend: KAN's proposed foundations become links with AI evidence."""
    flow = GraphWorkflow(kb, pipeline(kan_web(web)), None)
    flow.prerequisites(KAN)
    assert GD not in kb.graph.prerequisites(KAN, 1).prerequisites_of(KAN)

    def proposal(kwargs) -> dict:
        answer = graph_answer()(kwargs)
        answer["concepts"][0].update(foundations=[
            {"name": "multilayer perceptron", "why": "KANs replace its fixed activation functions"},
            {"name": "splines", "why": "each edge learns a spline function"},
            {"name": "gradient descent", "why": "how the splines are trained"}],
            related=[{"name": "multilayer perceptron", "relation": "alternative to", "why": "same role"}])
        return answer

    fake = FakeClaude([proposal, *[graph_answer()] * 5])
    flow.ai = AIClient(Settings(home=None, ai_provider="claude", anthropic_api_key="k"), create=fake)
    report = flow.prerequisites(KAN, all_links=True)
    request = calls_for(fake, "links")[0]
    assert request["output_config"]["format"]["type"] == "json_schema", "structured output, no web search"
    assert "tools" not in request
    assert report.proposed >= 1 and report.problems == []
    assert {MLP, GD} <= set(report.graph.prerequisites_of(KAN))
    default = flow.prerequisites(KAN).graph
    assert MLP in default.prerequisites_of(KAN), "the model and the structure (the Wikipedia lead) agree: confirmed"
    assert GD not in default.prerequisites_of(KAN) and default.suggested >= 1, "the model alone: on request only"
    added = graph_repo.edge(kb.db.conn, GD, KAN, "prerequisite_of")
    assert [e.kind for e in kb.graph.evidence([added.id])[added.id]] == ["ai_proposal"]
    stored = kb.graph.cached_proposal(KAN, "links", template_for("links").version)
    assert stored.unresolved == [("splines", "foundation")], "a name the dictionary cannot place is kept, not guessed"
    assert not graph_repo.linked(kb.db.conn, KAN, MLP) or all(
        e.type != "related_to" for e in graph_repo.linked(kb.db.conn, KAN, MLP)), "a foundation is not also related"

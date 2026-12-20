"""Tavily web search (Phase 5b research): request shape, parsing, errors and use as cited evidence.

The replies here are constructed in Tavily's documented response shape
(docs.tavily.com, Search endpoint), not recorded; no test sends a request.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

import httpx
import pytest

from vectorscout.ai.client import AIClient
from vectorscout.config import Settings, load_settings
from vectorscout.fetch.adapters import tavily, wikidata, wikipedia
from vectorscout.fetch.adapters.base import AdapterError
from vectorscout.fetch.http import FetchError, HttpClient
from vectorscout.fetch.limiter import HostLimiter, RateLimited
from vectorscout.fetch.pipeline import FetchPipeline, limit_intervals
from vectorscout.knowledge.api import KnowledgeAPI
from vectorscout.knowledge.graph import candidates
from vectorscout.storage.db import Database
from vectorscout.storage.repos import fetch_state
from vectorscout.storage.repos import graph as graph_repo
from vectorscout.workflows.graph import GraphWorkflow

from conftest import FakeGemini, FakeWeb, HashingEmbedder, calls_for, graph_answer, recording

KEY = "tvly-test-secret"
KAN, GD = "Q136697096", "Q1199743"
PAGE = "https://example.org/kan-explained"


def reply(*results: dict) -> str:
    return json.dumps({"query": "q", "answer": None, "images": [], "results": list(results),
                       "response_time": 0.9, "request_id": "r1"})


def result(url: str = PAGE, title: str = "KANs explained", content: str = "KANs learn splines by gradient descent.",
           score: float = 0.8) -> dict:
    return {"title": title, "url": url, "content": content, "score": score, "raw_content": None}


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "v.db")
    _ = database.conn  # open and migrate
    yield database
    database.close()


@pytest.fixture
def pipeline(db, clock):
    made = []

    def make(web: FakeWeb, key: str | None = KEY) -> FetchPipeline:
        limiter = HostLimiter(db.path, clock_ms=clock, sleep=clock.sleep, jitter_ms=lambda: 0,
                              intervals=limit_intervals(None))
        http = HttpClient(limiter, transport=web.transport, log=lambda **kw: fetch_state.log_fetch(limiter.conn, **kw))
        pipe = FetchPipeline(http, db, tavily_api_key=key, now=lambda: datetime(2026, 12, 21, 12, tzinfo=UTC))
        made.append(pipe)
        return pipe

    yield make
    for pipe in made:
        pipe.close()


# -- adapter -------------------------------------------------------------------------------


def test_the_request_is_one_basic_search_without_answers_or_raw_pages():
    body = tavily.search_body("x " * 400, 5)
    assert body["search_depth"] == "basic" and body["max_results"] == 5
    assert body["include_answer"] is False and body["include_raw_content"] is False
    assert len(body["query"]) <= tavily.MAX_QUERY_CHARS
    assert "wikipedia.org" in body["exclude_domains"], "the Wikipedia lead is fetched separately"
    assert "exclude_domains" not in tavily.search_body("q", exclude_wikipedia=False)
    assert tavily.headers(KEY) == {"Authorization": f"Bearer {KEY}"}


def test_results_without_content_or_a_web_url_are_dropped_and_the_rest_sorted():
    text = reply(result(score=0.3), result(url="https://b.org", score=0.9), result(content=""),
                 result(url="ftp://c.org"), {"title": "no url", "content": "x"})
    assert [r.url for r in tavily.parse_search(text)] == ["https://b.org", PAGE]
    with pytest.raises(AdapterError):
        tavily.parse_search("<html>")


def test_the_key_is_read_from_the_environment_and_never_shown():
    settings = load_settings({"TAVILY_API_KEY": KEY})
    assert settings.tavily_api_key == KEY and KEY not in repr(settings)
    assert load_settings({}).tavily_api_key is None


# -- pipeline ------------------------------------------------------------------------------


def test_search_posts_json_with_the_key_in_a_header_only(pipeline, web, db):
    web.add(tavily.SEARCH_URL, lambda req: httpx.Response(200, text=reply(result())))
    pipe = pipeline(web)
    found = pipe.search_web("Kolmogorov–Arnold network")
    assert [r.url for r in found] == [PAGE]
    req = web.requests[0]
    assert req.method == "POST" and req.headers["authorization"] == f"Bearer {KEY}"
    assert json.loads(req.content)["query"] == "Kolmogorov–Arnold network"
    assert KEY not in str(req.url)
    logged = fetch_state.fetch_log(db.conn, tavily.HOST)
    assert len(logged) == 1 and all(KEY not in str(tuple(row)) for row in logged)


def test_each_search_is_logged_as_one_credit(pipeline, web, db):
    from vectorscout.storage.repos import usage

    web.add(tavily.SEARCH_URL, httpx.Response(200, text=reply(result())), httpx.Response(432))
    pipe = pipeline(web)
    pipe.usage = lambda **kw: usage.record(db.conn, **kw)
    pipe.search_web("q")
    with pytest.raises(FetchError):
        pipe.search_web("q")
    rows = [(r["command"], r["model"], r["status"]) for r in usage.rows(db.conn)]
    assert rows == [("search_web", "tavily-basic", "ok")], "a refused search is not charged or logged"
    assert usage.searches_since(db.conn, "2000-01-01T00:00:00.000Z") == 1


def test_no_key_means_no_search(pipeline, web):
    pipe = pipeline(web, key=None)
    assert not pipe.can_search_web and pipe.search_web("anything") == [] and web.requests == []


def test_errors_keep_their_status_and_429_backs_off(pipeline, web):
    web.add(tavily.SEARCH_URL, httpx.Response(432, json={"detail": {"error": "plan limit"}}))
    pipe = pipeline(web)
    with pytest.raises(FetchError) as caught:
        pipe.search_web("q")
    assert caught.value.status == 432 and KEY not in str(caught.value)
    assert "used up" in tavily.problem(432) and "TAVILY_API_KEY" in tavily.problem(401)


def test_rate_limit_answers_back_off(pipeline, web):
    web.add(tavily.SEARCH_URL, httpx.Response(429, headers={"Retry-After": "30"}))
    pipe = pipeline(web)
    with pytest.raises(RateLimited) as caught:
        pipe.search_web("q")
    assert caught.value.backoff and caught.value.wait_ms >= 30_000


# -- research ------------------------------------------------------------------------------


@pytest.fixture
def kb(db, monkeypatch):
    """KAN taken out of the bundled graph, as in the graph API tests."""
    version, evidence = candidates.load_bundle()
    evidence = dict(evidence)
    evidence.pop(KAN)
    for cid, ev in list(evidence.items()):
        if KAN in ev.links or any(KAN in t for t in ev.claims.values()):
            evidence[cid] = candidates.ConceptEvidence(
                cid, {r: tuple(x for x in t if x != KAN) for r, t in ev.claims.items()}, ev.year,
                ev.links - {KAN}, ev.lead - {KAN})
    monkeypatch.setattr(candidates, "load_bundle", lambda: (version, evidence))
    return KnowledgeAPI(db, HashingEmbedder())


def kan_web(web: FakeWeb, *search) -> FakeWeb:
    web.add(wikidata.API_URL, lambda req: httpx.Response(200, text=recording("wikidata_claims_kan.json")))
    web.add(wikipedia.API_URL, lambda req: httpx.Response(200, text=recording("wikipedia_links_kan.json")))
    web.add(tavily.SEARCH_URL, *search)
    return web


BACKPROP, DL = "Q798503", "Q197536"
PAGE2 = "https://example.org/kan-tutorial"


def sid(contents: str, title: str) -> str:
    """The citation ID the prompt gave the source with this title."""
    found = re.search(rf"^\[(S\d+)\] {re.escape(title)}", contents, flags=re.M)
    assert found, f"{title!r} is not in the evidence"
    return found.group(1)


def links(*names: str, source: str) -> dict:
    return {"foundations": [{"name": n, "why": "needed", "sources": [source]} for n in names], "related": []}


@pytest.fixture
def one_concept(monkeypatch):
    """Route tests look at one concept: research stops after KAN (its prerequisites are tested separately)."""
    from vectorscout.workflows import graph as graph_flow

    monkeypatch.setattr(graph_flow, "RESEARCH_PER_RUN", 1)


def research_flow(kb, pipeline, web, answers, key: str | None = KEY):
    fake = FakeGemini([graph_answer(known=False), *answers, *[graph_answer()] * 5])
    return GraphWorkflow(kb, pipeline(web, key), AIClient(Settings(home=None, gemini_api_key="k"), create=fake)), fake


def searches(web: FakeWeb) -> list[httpx.Request]:
    return [r for r in web.requests if r.url.host == tavily.HOST]


def test_a_strong_first_round_needs_one_search_and_one_call(kb, pipeline, web, db, one_concept):
    kan_web(web, lambda req: httpx.Response(200, text=reply(result())))

    def sourced(kwargs) -> dict:
        assert "KANs learn splines by gradient descent." in kwargs["contents"], "search results are evidence"
        return links("gradient descent", "backpropagation", "deep learning",
                     source=sid(kwargs["contents"], "KANs explained"))

    flow, fake = research_flow(kb, pipeline, web, [sourced])
    report = flow.prerequisites(KAN)
    assert report.problems == [] and report.researched == 1 and report.searched == 1
    assert len(calls_for(fake, "links_sourced")) == 1
    body = json.loads(searches(web)[0].content)
    assert body["exclude_domains"] == ["wikipedia.org"], "the Wikipedia lead is already evidence"
    added = graph_repo.edge(db.conn, GD, KAN, "prerequisite_of")
    assert [(e.kind, e.source_url) for e in kb.graph.evidence([added.id])[added.id]] == [("ai_research", PAGE)]
    flow.prerequisites(KAN)
    tasks = [c["contents"] for c in calls_for(fake, "links_sourced")]
    assert sum("The concept: Kolmogorov" in c for c in tasks) == 1, "KAN researched once, kept"
    assert len(tasks) > 1, "the next run researches its next prerequisite"


def test_a_weak_round_searches_once_more_and_combines_both(kb, pipeline, web, db, one_concept):
    kan_web(web, httpx.Response(200, text=reply(result())),
            httpx.Response(200, text=reply(result(), result(url=PAGE2, title="KAN tutorial", content="Backprop."))))

    def first(kwargs) -> dict:
        return links("gradient descent", source=sid(kwargs["contents"], "KANs explained"))

    def second(kwargs) -> dict:
        contents = kwargs["contents"]
        assert contents.count("KANs explained") == 1, "a page found twice is given once"
        return links("backpropagation", source=sid(contents, "KAN tutorial"))

    flow, fake = research_flow(kb, pipeline, web, [first, second])
    report = flow.prerequisites(KAN)
    assert report.problems == [] and report.searched == 2 == len(searches(web))
    assert len(calls_for(fake, "links_sourced")) == 2, "both rounds weak: stopped by the limits, not looping"
    assert "prerequisites" in json.loads(searches(web)[1].content)["query"]
    for pre, page in ((GD, PAGE), (BACKPROP, PAGE2)):
        added = graph_repo.edge(db.conn, pre, KAN, "prerequisite_of")
        assert [e.source_url for e in kb.graph.evidence([added.id])[added.id]] == [page]


def test_a_used_up_plan_is_reported_and_research_goes_on_without_search(kb, pipeline, web, one_concept):
    kan_web(web, httpx.Response(432, json={"detail": {"error": "plan limit"}}))
    flow, fake = research_flow(kb, pipeline, web, [graph_answer()])
    report = flow.prerequisites(KAN)
    assert report.searched == 0 and report.researched == 1, "the Wikipedia lead is still evidence"
    assert len(searches(web)) == 1 and len(calls_for(fake, "links_sourced")) == 1
    assert any("used up" in p for p in report.problems)


def test_without_a_key_research_uses_only_what_is_stored(kb, pipeline, web, one_concept):
    kan_web(web, httpx.Response(500))
    flow, fake = research_flow(kb, pipeline, web, [graph_answer()], key=None)
    report = flow.prerequisites(KAN)
    assert searches(web) == [] and report.searched == 0 and report.researched == 1
    assert "(Wikipedia)" in calls_for(fake, "links_sourced")[0]["contents"]


def test_without_the_wikipedia_lead_search_may_return_wikipedia(kb, pipeline, web, monkeypatch, one_concept):
    from vectorscout.workflows import graph as graph_flow

    monkeypatch.setattr(graph_flow, "RESEARCH_WIKIPEDIA_LEAD", False)
    kan_web(web, lambda req: httpx.Response(200, text=reply(result())))
    flow, fake = research_flow(kb, pipeline, web, [graph_answer(), graph_answer()])
    flow.prerequisites(KAN)
    assert "exclude_domains" not in json.loads(searches(web)[0].content)
    assert "(Wikipedia)" not in calls_for(fake, "links_sourced")[0]["contents"]


def test_langsmith_tracing_stays_off_even_when_the_environment_asks_for_it(kb, pipeline, web, monkeypatch, one_concept):
    import langsmith.client

    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    sent = []
    monkeypatch.setattr(langsmith.client.Client, "create_run", lambda *a, **k: sent.append(1))
    monkeypatch.setattr(langsmith.client.Client, "batch_ingest_runs", lambda *a, **k: sent.append(1))
    kan_web(web, lambda req: httpx.Response(200, text=reply(result())))
    flow, _ = research_flow(kb, pipeline, web, [graph_answer(), graph_answer()])
    flow.prerequisites(KAN)
    assert sent == [] and all(r.url.host != "api.smith.langchain.com" for r in web.requests)


def test_unsaved_sources_get_their_own_citation_ids():
    from vectorscout.ai.prompts import number_evidence
    from vectorscout.knowledge.retrieval import Evidence
    from vectorscout.storage.repos.documents import DocumentRow

    def ev(doc_id: int, url: str) -> Evidence:
        return Evidence(DocumentRow(doc_id, "web", "t", url, None, [], None, None, {}), -1, "text", 0.0, True)

    numbered = number_evidence([ev(-1, "https://a.org"), ev(-1, "https://b.org"), ev(-1, "https://a.org"),
                                ev(7, "https://c.org"), ev(7, "https://c.org")])
    assert [n.id for n in numbered] == ["S1", "S2", "S1", "S3", "S3"]


def test_a_failed_search_stops_searching_for_the_rest_of_the_run(kb, pipeline, web):
    kan_web(web, httpx.Response(432, json={"detail": {"error": "plan limit"}}))
    flow, fake = research_flow(kb, pipeline, web, [graph_answer()] * 4)
    report = flow.prerequisites(KAN)
    assert len(searches(web)) == 1, "KAN's prerequisites are not searched once the plan is used up"
    assert sum("used up" in p for p in report.problems) == 1, "reported once"
    assert report.search_failed


def test_with_a_key_known_concepts_are_researched_too_concept_first(kb, pipeline, web, monkeypatch):
    kan_web(web, lambda req: httpx.Response(200, text=reply(result())))
    fake = FakeGemini([graph_answer(known=True), *[graph_answer()] * 12])
    flow = GraphWorkflow(kb, pipeline(web), AIClient(Settings(home=None, gemini_api_key="k"), create=fake))
    report = flow.prerequisites(KAN)
    tasks = [c["contents"] for c in calls_for(fake, "links_sourced")]
    assert tasks and "The concept: Kolmogorov" in tasks[0], "the concept itself first"
    from vectorscout.workflows.graph import RESEARCH_PER_RUN
    assert 1 <= report.researched <= RESEARCH_PER_RUN and report.searched <= 2 * RESEARCH_PER_RUN

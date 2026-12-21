"""Phase 10 against faked providers: request shapes, failures and empty or contradictory results.

The Semantic Scholar reply for `archive` (tests/fixtures/s2_classics_sample.json) is constructed in the API's
documented shape, not recorded; Tavily replies likewise (docs.tavily.com). No test sends a request.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest

from vectorscout.fetch.adapters import semantic_scholar
from vectorscout.rendering.model import ItemList, Note

from conftest import WIKI, calls_for, recording, request_text, research_answer, research_model, run_ok, wiki_page

KEY = "tvly-test-secret"
EMPTY_FEED = ('<?xml version="1.0" encoding="UTF-8"?><feed xmlns="http://www.w3.org/2005/Atom" '
              'xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/"><title>arXiv Query</title>'
              '<opensearch:totalResults>0</opensearch:totalResults></feed>')
S2_PATH = ("api.semanticscholar.org", "/graph/v1/paper/search")
ARXIV_PATH = ("export.arxiv.org", "/api/query")


TODAY = datetime(2026, 12, 21, 12, tzinfo=UTC)  # `archive` asks for work up to 2021


@pytest.fixture
def research(search_shell, web):
    def make(**overrides):
        web.add(WIKI, wiki_page)
        model = research_model(**overrides)
        shell, _ = search_shell(ai=model)
        run_ok(shell, "path create study")
        shell.services.scan.now = lambda: TODAY  # research uses scan's clock: `archive` years never drift
        return shell, model

    return make


def notes(out) -> str:
    return " ".join(b.text for b in out.blocks if isinstance(b, Note))


def test_classic_search_asks_for_old_widely_cited_papers_with_only_the_fields_used():
    params = semantic_scholar.classic_params("natural language processing", 2021, 100)
    assert params == {"query": "natural language processing", "limit": "20", "fields": semantic_scholar.FIELDS,
                      "year": "-2021", "minCitationCount": "100"}
    docs = semantic_scholar.parse_search(recording("s2_classics_sample.json"))
    assert [d.published_at[:4] for d in docs] == ["1997", "2003", "2013", "2014", "2017", "2025"]
    assert docs[0].url == "https://doi.org/10.1162/neco.1997.9.8.1735" and docs[2].publisher == "arXiv"


def test_archive_sends_the_filters_and_no_key_without_one(research, web):
    web.routes[S2_PATH] = [lambda req: httpx.Response(200, text=recording("s2_classics_sample.json"))]
    shell, _ = research()
    run_ok(shell, 'archive "natural language processing"')
    [req] = [r for r in web.requests if r.url.host == "api.semanticscholar.org"]
    assert req.url.params["year"] == "-2021" and "x-api-key" not in req.headers
    run_ok(shell, 'archive "natural language processing"')
    assert len([r for r in web.requests if r.url.host == "api.semanticscholar.org"]) == 1, "once a day"


def test_expand_with_arxiv_down_answers_from_the_rest_and_says_so(research, web):
    web.routes[ARXIV_PATH] = [httpx.Response(503, text="busy")]
    shell, model = research()
    out = run_ok(shell, 'expand "quantization"')
    assert len(calls_for(model, "expand")) == 1 and "arXiv" in notes(out)
    assert "Asked Semantic Scholar" in notes(out)


def test_archive_when_semantic_scholar_refuses_reports_it_and_makes_no_call(research, web):
    web.routes[S2_PATH] = [httpx.Response(429, headers={"Retry-After": "60"}, text="slow down")]
    shell, model = research()
    out = run_ok(shell, 'archive "a field nobody has stored"')
    assert calls_for(model, "archive") == [] and "Semantic Scholar" in notes(out)


def test_whatif_with_nothing_found_makes_no_call(research, web):
    web.routes[S2_PATH] = [lambda req: httpx.Response(200, json={"total": 0, "data": []})]
    web.routes[ARXIV_PATH] = [lambda req: httpx.Response(200, text=EMPTY_FEED)]
    shell, model = research()
    out = run_ok(shell, 'whatif "zxqv frobnication"')
    assert calls_for(model, "whatif") == [] and "Nothing related was found" in notes(out)


def test_whatif_contradicting_itself_is_asked_again(research):
    def exists_without_proof(kwargs):
        if "Your previous answer was rejected" in request_text(kwargs)[1]:
            return None
        return {**research_answer(kwargs), "status": "already exists", "related": []}

    shell, model = research(**{"`whatif` writer": exists_without_proof})
    run_ok(shell, 'whatif "quantized attention"')
    calls = calls_for(model, "whatif")
    assert len(calls) == 2 and 'status "already exists" needs the related work' in request_text(calls[1])[1]


def tavily_reply(req: httpx.Request) -> httpx.Response:
    return httpx.Response(200, text=json.dumps({"query": "q", "answer": None, "images": [], "request_id": "r1",
                                                "response_time": 0.5, "results": [
        {"title": "GraphRAG explained", "url": "https://example.org/graphrag", "score": 0.9, "raw_content": None,
         "content": "GraphRAG combines retrieval-augmented generation with a knowledge graph of the corpus."}]}))


def test_whatif_makes_one_web_search_with_a_tavily_key(research, web):
    web.add("https://api.tavily.com/search", tavily_reply)
    shell, model = research()
    shell.services.graph.fetch._tavily_api_key = KEY
    out = run_ok(shell, 'whatif "retrieval-augmented generation with a knowledge graph"')
    [req] = [r for r in web.requests if r.url.host == "api.tavily.com"]
    assert json.loads(req.content)["max_results"] == 3
    [call] = calls_for(model, "whatif")
    assert "GraphRAG explained" in request_text(call)[1]
    assert "the web (Tavily)" in notes(out) and "1 web result" in notes(out)
    assert KEY not in " ".join(out.texts())


def test_whatif_web_search_failing_still_answers_from_papers(research, web):
    web.add("https://api.tavily.com/search", httpx.Response(432, text="plan limit"))
    shell, model = research()
    shell.services.graph.fetch._tavily_api_key = KEY
    out = run_ok(shell, 'whatif "retrieval-augmented generation with a knowledge graph"')
    assert len(calls_for(model, "whatif")) == 1 and "Tavily" in notes(out)
    assert any(isinstance(b, ItemList) for b in out.blocks)


# -- whatif search planning (live run 2026-12-21: arXiv got a 15-word idea as one phrase and found nothing) --

LONG_IDEA = "retrieval that uses a prerequisite graph to order what it retrieves for students"


def _arxiv_queries(web) -> list[str]:
    return [r.url.params["search_query"] for r in web.requests if (r.url.host, r.url.path) == ARXIV_PATH]


def test_a_long_idea_is_planned_into_short_searches_once(research, web):
    shell, model = research()
    run_ok(shell, f'whatif "{LONG_IDEA}"')
    [plan] = calls_for(model, "plan")
    queries = _arxiv_queries(web)
    assert queries and all(len(q.split()) <= 8 for q in queries), queries
    assert not any("prerequisite graph to order" in q for q in queries), "the long idea is not sent as a phrase"
    assert all(" AND " in q for q in queries), "every word of a planned search must appear, in any order"
    before = len(calls_for(model, "plan"))
    run_ok(shell, f'whatif "{LONG_IDEA}" --refresh')
    assert len(calls_for(model, "plan")) == before, "the plan is remembered, never asked for twice"


def test_too_few_papers_allows_exactly_one_broader_round(research, web):
    web.routes[S2_PATH] = [lambda req: httpx.Response(200, json={"total": 0, "data": []})]
    web.routes[ARXIV_PATH] = [lambda req: httpx.Response(200, text=EMPTY_FEED)]
    shell, model = research()
    out = run_ok(shell, f'whatif "{LONG_IDEA}"')
    plans = calls_for(model, "plan")
    assert len(plans) == 2 and "too few papers" in request_text(plans[1])[1], "one plan, one broader round, no more"
    queries = _arxiv_queries(web)
    assert len(queries) == len(set(queries)) == 4, queries
    assert "Nothing related was found" in notes(out)


def test_a_failed_plan_falls_back_to_the_idea_as_written(research, web):
    shell, model = research(**{"`plan` writer": {"queries": ["x"]}})
    out = run_ok(shell, f'whatif "{LONG_IDEA}"')
    assert len(calls_for(model, "plan")) == 2, "asked once more, then given up"
    assert any("prerequisite graph" in q for q in _arxiv_queries(web))
    assert "Could not plan the searches" in notes(out)


def test_arxiv_terms_must_all_appear_and_a_plain_topic_stays_one_phrase():
    from vectorscout.fetch.adapters import arxiv

    assert arxiv.search_params("mixture of experts")["search_query"] == 'all:"mixture of experts"'
    both = arxiv.search_params("ignored", terms=["retrieval-augmented generation", "graph (theory)"])
    assert both["search_query"] == 'all:"retrieval-augmented generation" AND all:"graph theory"'


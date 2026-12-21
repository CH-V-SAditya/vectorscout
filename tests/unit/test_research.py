"""Phase 10: `expand`, `archive`, `whatif` and `scan week`, through the real shell with the web and model faked."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest

from vectorscout.knowledge import stories
from vectorscout.rendering.model import Heading, ItemList, Note, Paragraph
from vectorscout.workflows.concept_commands import CACHED_NOTE

from conftest import WIKI, calls_for, recording, request_text, research_model, run_ok, wiki_page

S2 = "https://api.semanticscholar.org/graph/v1/paper/search"
ARXIV = "https://export.arxiv.org/api/query"


def blocks(out, kind):
    return [b for b in out.blocks if isinstance(b, kind)]


def notes(out) -> str:
    return " ".join(n.text for n in blocks(out, Note))


def requests_to(web, host: str) -> list[httpx.Request]:
    return [r for r in web.requests if r.url.host == host]


TODAY = datetime(2026, 12, 21, 12, tzinfo=UTC)  # `archive` asks for work up to 2021


@pytest.fixture
def research(search_shell, web):
    """A shell in path `study` whose model answers the research commands."""

    def make(**overrides):
        web.add(WIKI, wiki_page)
        model = research_model(**overrides)
        shell, _ = search_shell(ai=model)
        run_ok(shell, "path create study")
        shell.services.scan.now = lambda: TODAY  # research uses scan's clock: `archive` years never drift
        return shell, model

    return make


def classics(web) -> None:
    """Semantic Scholar answers with older, widely cited papers (and one too new, which is dropped)."""
    web.routes[("api.semanticscholar.org", "/graph/v1/paper/search")] = [
        lambda req: httpx.Response(200, text=recording("s2_classics_sample.json"))]


# -- expand ---------------------------------------------------------------------------------------------


def test_expand_combines_every_source_into_one_explanation(research, web):
    shell, model = research()
    out = run_ok(shell, 'expand "quantization"')
    assert len(calls_for(model, "expand")) == 1
    assert out.command == "expand" and out.title == "Expand: quantization"
    assert [b.text for b in blocks(out, Heading)] == ["How it works", "Variants", "Limits"]
    assert not blocks(out, ItemList), "one explanation, never a list of articles"
    assert len(out.sources) >= 3
    assert len(requests_to(web, "export.arxiv.org")) == 1 and len(requests_to(web, "api.semanticscholar.org")) == 1
    assert "Asked arXiv" in notes(out) and "new papers stored" in notes(out)
    assert shell.services.search.knowledge.document_count(shell.state.path.id) > 0, "what was found joins the path"


def test_expand_again_the_same_day_asks_nobody(research, web):
    shell, model = research()
    run_ok(shell, 'expand "quantization"')
    before, calls = len(web.requests), len(model.calls)
    out = run_ok(shell, 'expand "quantization"')
    assert len(web.requests) == before and len(model.calls) == calls
    assert CACHED_NOTE in notes(out) and "Reused today's results" in notes(out)


def test_expand_must_combine_several_sources(research):
    def one_source(kwargs):
        if "Your previous answer was rejected" in request_text(kwargs)[1]:
            return None
        return {"overview": "It is a method [S1].",
                "sections": [{"heading": h, "text": "Described [S1]."} for h in ("A", "B", "C")],
                "open_questions": ""}

    shell, model = research(**{"`expand` writer": one_source})
    run_ok(shell, 'expand "quantization"')
    calls = calls_for(model, "expand")
    assert len(calls) == 2 and "combine the sources" in request_text(calls[1])[1]


def test_expand_works_on_a_reference(research):
    shell, model = research()
    shell.handle('search "quantization"')
    out = run_ok(shell, "expand [1]")
    assert out.title.startswith("Expand: ") and len(calls_for(model, "expand")) == 1


# -- archive --------------------------------------------------------------------------------------------


def test_archive_asks_for_older_widely_cited_work_and_orders_milestones_in_time(research, web):
    classics(web)
    shell, model = research()
    out = run_ok(shell, 'archive "natural language processing"')
    [s2] = requests_to(web, "api.semanticscholar.org")
    assert s2.url.params["year"] == "-2021" and s2.url.params["minCitationCount"] == "100"
    [call] = calls_for(model, "archive")
    assert "Too New" not in request_text(call)[1], "papers newer than five years are left out"
    [timeline] = blocks(out, ItemList)
    assert timeline.style == "timeline"
    years = [int(dict(i.fields)["period"]) for i in timeline.items]
    assert years == sorted(years) and years[0] <= 1997, "oldest first, whatever order the model gave"
    lstm = next(i for i in timeline.items if i.label == "Long Short-Term Memory")
    assert lstm.concept_id, "milestones that name a known concept can be drilled into"


def test_archive_rejects_a_period_its_sources_do_not_support(research, web):
    classics(web)

    def wrong_year(kwargs):
        if "Your previous answer was rejected" in request_text(kwargs)[1]:
            return None
        from conftest import research_answer

        answer = research_answer(kwargs)
        answer["milestones"][0]["period"] = "1950"
        return answer

    shell, model = research(**{"`archive` writer": wrong_year})
    run_ok(shell, 'archive "natural language processing"')
    calls = calls_for(model, "archive")
    assert len(calls) == 2 and "does not match the dates" in request_text(calls[1])[1]


def test_archive_with_no_older_work_makes_no_call(research, web):
    web.routes[("api.semanticscholar.org", "/graph/v1/paper/search")] = [
        lambda req: httpx.Response(200, json={"total": 0, "data": []})]
    shell, model = research()
    out = run_ok(shell, 'archive "a brand new field"')
    assert calls_for(model, "archive") == [] and "nothing to answer from" in notes(out)


# -- whatif ---------------------------------------------------------------------------------------------


def test_whatif_splits_the_idea_searches_combinations_and_labels_every_section(research, web):
    shell, model = research()
    idea = "retrieval-augmented generation with a knowledge graph"
    flow_names = _names(shell, idea)
    assert len(flow_names) >= 2, flow_names
    out = run_ok(shell, f'whatif "{idea}"')
    queries = [r.url.params["search_query"] for r in requests_to(web, "export.arxiv.org")]
    assert len(queries) == 2, "the idea, then a pair of its concepts"
    assert queries[0].count("all:") == 1 and queries[1].count(" AND ") == 1, "a pair: both concepts must appear"
    assert [b.text for b in blocks(out, Heading)] == ["IDEA", "RELATED", "STATUS", "WHY", "WHAT'S NEW", "CONCLUSION"]
    assert len(blocks(out, ItemList)[0].items) == 2
    assert "Novelty is judged against these sources only" in notes(out)
    assert "api.tavily.com" not in web.hosts(), "no web search without a Tavily key"


def _names(shell, idea: str) -> list[str]:
    from vectorscout.commands.research import workflow
    from vectorscout.workflows.research import ResearchWorkflow

    graphs = shell.services.graph
    from vectorscout.workflows.concept_commands import ConceptCommands

    flow = ResearchWorkflow(ConceptCommands(graphs.knowledge, None, None), None)
    assert workflow  # the command module builds the same workflow
    return flow.idea_concepts(idea)


def test_whatif_never_claims_absolute_novelty(research):
    def boastful(kwargs):
        if "Your previous answer was rejected" in request_text(kwargs)[1]:
            return None
        from conftest import research_answer

        return {**research_answer(kwargs), "status": "possibly novel", "conclusion": "This has never been done."}

    shell, model = research(**{"`whatif` writer": boastful})
    out = run_ok(shell, 'whatif "quantization of attention heads"')
    calls = calls_for(model, "whatif")
    assert len(calls) == 2 and "novelty is relative" in request_text(calls[1])[1]
    assert "never been done" not in " ".join(out.texts())


def test_whatif_needs_an_idea(research, web):
    shell, model = research()
    before = len(web.requests)
    shell.handle("whatif")
    assert len(web.requests) == before and calls_for(model, "whatif") == []


# -- scan week -------------------------------------------------------------------------------------------


def test_trends_group_close_stories_and_drop_lone_ones():
    vectors = {1: [1.0, 0.0, 0.0], 2: [0.95, 0.1, 0.0], 3: [0.0, 1.0, 0.0], 4: [0.1, 0.97, 0.0], 5: [0.0, 0.0, 1.0],
               6: [0.9, 0.05, 0.1]}
    groups, alone = stories.trends([1, 3, 5, 2, 4, 6], vectors, threshold=0.8)
    assert groups == [[1, 2, 6], [3, 4]] and alone == [5]


def test_trends_rank_by_their_stories_and_keep_stories_without_vectors_alone():
    vectors = {1: [1.0, 0.0], 2: [0.0, 1.0], 3: [0.0, 0.99], 4: [0.05, 1.0]}
    groups, alone = stories.trends([1, 9, 2, 3, 4], vectors, threshold=0.8)
    assert groups == [[2, 3, 4]] and alone == [1, 9]


def test_scan_week_describes_each_trend_from_its_own_stories(scan_shell, monkeypatch):
    monkeypatch.setattr(stories, "TREND_SIMILARITY", 0.3)
    model = research_model()
    shell, _, _ = scan_shell(ai=model)
    out = run_ok(shell, "scan week")
    [call] = calls_for(model, "scan_week")
    clusters = request_text(call)[1].count("\nCluster ")
    [trends] = blocks(out, ItemList)
    assert out.command == "scan" and trends.style == "cards" and len(trends.items) == clusters >= 1
    assert "trend" in notes(out) and out.sources
    assert out.suggestions[0] == "expand > [1]"


def test_scan_week_without_a_shared_theme_makes_no_call(scan_shell, monkeypatch):
    monkeypatch.setattr(stories, "TREND_SIMILARITY", 1.01)
    model = research_model()
    shell, _, _ = scan_shell(ai=model)
    out = run_ok(shell, "scan week")
    assert calls_for(model, "scan_week") == [] and "No trends this week" in notes(out)
    assert not blocks(out, Paragraph)

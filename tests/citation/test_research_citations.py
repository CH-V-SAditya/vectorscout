"""Phase 10 citation contract: syntheses, periods, statuses and trends are backed by the sources they cite."""

from __future__ import annotations

import re

import httpx
import pytest

from vectorscout.knowledge import stories
from vectorscout.rendering.citations import citation_problems, cited_ids, uncited_sentences
from vectorscout.rendering.model import Heading, ItemList, Paragraph
from vectorscout.workflows.research import PERIOD_SLACK_Y, period_start

from conftest import WIKI, calls_for, recording, request_text, research_model, run_ok, wiki_page


@pytest.fixture
def research(search_shell, web):
    web.add(WIKI, wiki_page)
    model = research_model()
    shell, _ = search_shell(ai=model)
    run_ok(shell, "path create study")
    return shell, model


def ids_in(text: str) -> set[str]:
    return {f"S{n}" for n in re.findall(r"\[S(\d+)\]", text)}


def test_expand_is_one_cited_synthesis_of_several_sources(research):
    shell, _ = research
    out = run_ok(shell, 'expand "quantization"')
    assert citation_problems(out) == []
    prose = [b.text for b in out.blocks if isinstance(b, Paragraph)]
    assert prose and all(uncited_sentences(p) == [] for p in prose)
    assert len(cited_ids(out)) >= 3 and {s.id for s in out.sources} == cited_ids(out)


def test_every_archive_period_matches_the_dates_of_what_it_cites(research, web):
    web.routes[("api.semanticscholar.org", "/graph/v1/paper/search")] = [
        lambda req: httpx.Response(200, text=recording("s2_classics_sample.json"))]
    shell, _ = research
    out = run_ok(shell, 'archive "natural language processing"')
    assert citation_problems(out) == []
    dates = {s.id: int(s.date[:4]) for s in out.sources if s.date}
    [timeline] = [b for b in out.blocks if isinstance(b, ItemList)]
    for item in timeline.items:
        why = item.body.split("\nNext:")[0]
        cited = [dates[s] for s in ids_in(why) if s in dates]
        start = period_start(dict(item.fields)["period"])
        assert cited and min(cited) - PERIOD_SLACK_Y <= start <= max(cited) + PERIOD_SLACK_Y, item.label


def test_whatif_status_and_related_work_cite_listed_sources(research):
    shell, _ = research
    out = run_ok(shell, 'whatif "retrieval-augmented generation with a knowledge graph"')
    assert citation_problems(out) == []
    listed = {s.id for s in out.sources}
    [related] = [b for b in out.blocks if isinstance(b, ItemList)]
    for item in related.items:
        sid = dict(item.fields)["source"].strip("[]")
        assert sid in listed and sid in ids_in(item.body)
    why = _after(out, "WHY")
    assert ids_in(why.text) and ids_in(why.text) <= listed


def _after(out, heading: str) -> Paragraph:
    for i, b in enumerate(out.blocks):
        if isinstance(b, Heading) and b.text == heading:
            return out.blocks[i + 1]
    raise AssertionError(heading)


def test_each_trend_cites_only_its_own_stories(scan_shell, monkeypatch):
    monkeypatch.setattr(stories, "TREND_SIMILARITY", 0.3)
    model = research_model()
    shell, _, _ = scan_shell(ai=model)
    out = run_ok(shell, "scan week")
    assert citation_problems(out) == []
    [call] = calls_for(model, "scan_week")
    clusters = {int(n): {s.strip() for s in members.split(",")}
                for n, members in re.findall(r"^Cluster (\d+): (.+)$", request_text(call)[1], flags=re.M)}
    [trends] = [b for b in out.blocks if isinstance(b, ItemList)]
    for n, item in enumerate(trends.items, 1):
        assert ids_in(item.body) and ids_in(item.body) <= clusters[n], item.label

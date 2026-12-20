"""API tests: the batched story-card call returns valid JSON for every story (Gemini and Claude, faked).

No request reaches either provider. The fakes receive exactly what the SDK
calls would and answer in their response shapes.
"""

from __future__ import annotations

import json

import pytest

from vectorscout.ai.answers import StoryCards
from vectorscout.ai.client import AIClient, json_schema
from vectorscout.config import Settings
from vectorscout.fetch.adapters import feeds
from vectorscout.knowledge.api import KnowledgeAPI
from vectorscout.storage.db import Database
from vectorscout.workflows.scan import ScanWorkflow

from conftest import FakeClaude, FakeGemini, HashingEmbedder, _evidence_ids, recording


@pytest.fixture
def kb(tmp_path):
    db = Database(tmp_path / "v.db")
    knowledge = KnowledgeAPI(db, HashingEmbedder())
    source = db.conn.execute("SELECT id FROM sources WHERE name = 'MarkTechPost'").fetchone()[0]
    docs = feeds.parse(recording("feed_marktechpost.xml"), publisher="MarkTechPost").documents
    knowledge.store_feed_items([(source, d) for d in docs])
    knowledge.build_stories("2026-01-01T00:00:00.000Z")
    yield knowledge
    db.close()


def stories(kb):
    ids = kb.recent_story_ids("2026-01-01T00:00:00.000Z")
    rows = kb.stories(ids)
    return [rows[i] for i in ids]


def card(sid: str, relevance: str = "High") -> dict:
    return {"story": sid, "headline": f"What happened in {sid}", "why_it_matters": "It changes inference cost.",
            "details": ["one", "two", "three", "four", "five", "six"], "category": "Research",
            "relevance": relevance}


def gemini_ids(kwargs) -> list[str]:
    import re
    return list(dict.fromkeys(re.findall(r"^\[(S\d+)\]", kwargs["contents"], flags=re.M)))


def gemini_client(fake) -> AIClient:
    return AIClient(Settings(home=None, gemini_api_key="k"), create=fake)


def test_gemini_gets_the_card_schema_and_every_story_gets_one_card(kb):
    fake = FakeGemini([lambda kw: {"cards": [card(s) for s in gemini_ids(kw)]}])
    flow = ScanWorkflow(kb, None, gemini_client(fake))
    rows = stories(kb)
    cards, problem = flow.write_cards(rows)
    assert problem is None and len(cards) == len(rows) == 3
    req = fake.calls[0]
    assert req["config"]["response_json_schema"] == json_schema(StoryCards)
    assert all(len(c["details"]) == 5 for c in cards.values()), "at most five details are kept"
    saved = kb.db.conn.execute("SELECT summary_json, category, relevance, summary_model FROM stories").fetchall()
    assert all(json.loads(r[0])["headline"].startswith("What happened") and r[1] == "Research" and r[2] == "High"
               and r[3] for r in saved)
    again, _ = flow.write_cards(stories(kb))
    assert len(fake.calls) == 1 and again == cards, "a story's card is never paid for twice"


def test_an_invented_story_id_is_asked_for_again(kb):
    def first(kw):
        ids = gemini_ids(kw)
        return {"cards": [card(s) for s in ids[:-1]] + [card("S99")]}

    fake = FakeGemini([first, lambda kw: {"cards": [card(s) for s in gemini_ids(kw)]}])
    cards, problem = ScanWorkflow(kb, None, gemini_client(fake)).write_cards(stories(kb))
    assert problem is None and len(cards) == 3 and len(fake.calls) == 2
    retry = fake.calls[1]["contents"]
    assert "S99 is not one of the stories" in retry and "missing cards" in retry


def test_cards_that_keep_failing_are_not_saved(kb):
    bad = {"cards": [card("S1"), card("S1")]}
    fake = FakeGemini([bad, bad])
    cards, problem = ScanWorkflow(kb, None, gemini_client(fake)).write_cards(stories(kb))
    assert cards == {} and problem.startswith("Summaries not shown")
    assert kb.db.conn.execute("SELECT count(*) FROM stories WHERE summary_json IS NOT NULL").fetchone()[0] == 0


def test_claude_returns_the_same_cards(kb):
    fake = FakeClaude([lambda kw: {"cards": [card(s, "Medium") for s in _evidence_ids(kw)]}])
    client = AIClient(Settings(home=None, ai_provider="claude", anthropic_api_key="k"), create=fake)
    cards, problem = ScanWorkflow(kb, None, client).write_cards(stories(kb))
    assert problem is None and len(cards) == 3
    assert fake.calls[0]["output_config"]["format"]["schema"] == json_schema(StoryCards)

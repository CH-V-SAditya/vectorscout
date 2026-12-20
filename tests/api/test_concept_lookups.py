"""Phase 3 API tests: Wikidata and Wikipedia lookups, and AI close calls, against recordings and fakes.

Recordings (real responses, saved 2026-12-20): Wikidata search and entities
for "Kolmogorov-Arnold network" (an AI architecture plus a scientific paper
with the same name) and for "Mamba" (a given name, two places, a player:
nothing about AI), Wikipedia's redirects to "Kolmogorov–Arnold Networks", and
Wikimedia's 429 reply. No test here sends a network request.
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest

from vectorscout.ai.client import AIClient
from vectorscout.config import Settings
from vectorscout.fetch.adapters import wikidata, wikipedia
from vectorscout.fetch.adapters.base import SourceDocument
from vectorscout.fetch.http import HttpClient, user_agent
from vectorscout.fetch.limiter import HostLimiter
from vectorscout.fetch.pipeline import FetchPipeline, limit_intervals
from vectorscout.knowledge.api import KnowledgeAPI
from vectorscout.storage.db import Database
from vectorscout.storage.repos import fetch_state, paths
from vectorscout.workflows.concepts import ConceptWorkflow, LinkSummary

from conftest import FakeGemini, FakeWeb, HashingEmbedder, recording

KAN = "Q136697096"
KAN_PAPER = "Q134718058"
ANN = "Q192776"
CONV, CELL = "Q17084460", "Q5058375"


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "v.db")
    _ = database.conn
    yield database
    database.close()


@pytest.fixture
def kb(db):
    kb = KnowledgeAPI(db, HashingEmbedder())
    kb.concepts.ensure_seed()
    return kb


@pytest.fixture
def make_pipeline(db, clock):
    made = []

    def make(web: FakeWeb, contact: str | None = None) -> FetchPipeline:
        limiter = HostLimiter(db.path, clock_ms=clock, sleep=clock.sleep, jitter_ms=lambda: 0,
                              intervals=limit_intervals(None, contact))
        http = HttpClient(limiter, contact=contact, transport=web.transport,
                          log=lambda **kw: fetch_state.log_fetch(limiter.conn, **kw))
        pipe = FetchPipeline(http, db, now=lambda: datetime(2026, 12, 21, 12, tzinfo=UTC))
        made.append(pipe)
        return pipe

    yield make
    for pipe in made:
        pipe.close()


def wikimedia(web: FakeWeb, name: str, *, redirects: bool = True) -> FakeWeb:
    """Wikidata answers the search and entity requests for `name` (kan | mamba) from the recordings."""
    def answer(req: httpx.Request) -> httpx.Response:
        action = req.url.params["action"]
        kind = "search" if action == "wbsearchentities" else "entities"
        return httpx.Response(200, text=recording(f"wikidata_{kind}_{name}.json"))

    web.add(wikidata.API_URL, answer)
    if redirects:
        web.add(wikipedia.API_URL, lambda req: httpx.Response(200, text=recording("wikipedia_redirects_kan.json")))
    return web


def forget(kb: KnowledgeAPI, concept_id: str) -> None:
    """The seed already holds some recorded items; drop one to see it found online."""
    kb.db.conn.execute("DELETE FROM concepts WHERE id = ?", (concept_id,))


# -- adapters on recordings -----------------------------------------------------------


def test_wikidata_recordings_parse_to_items_with_links():
    hits = wikidata.parse_search(recording("wikidata_search_kan.json"))
    assert [q for q, _ in hits] == [KAN, KAN_PAPER]
    items = wikidata.parse_entities(recording("wikidata_entities_kan.json"), dict(hits))
    kan, paper = items
    assert kan.description == "type of artificial neural network architecture" and ANN in kan.links
    assert kan.wikipedia_title == "Kolmogorov–Arnold Networks"
    assert "Q13442814" in paper.links, "a scholarly article"


def test_wikipedia_redirects_recording_parses_to_other_names():
    assert wikipedia.parse_redirects(recording("wikipedia_redirects_kan.json")) == ["Kolmogorov-Arnold Networks"]


def test_wikimedia_limits_follow_its_policy_with_and_without_contact():
    assert limit_intervals(None)[wikidata.HOST] == 6000, "10 requests a minute without contact details"
    assert limit_intervals(None, "me@example.org")[wikipedia.HOST] == 1000
    ua = user_agent("me@example.org")
    assert ua.startswith("VectorScout/") and "me@example.org" in ua and "httpx/" in ua


# -- lookups through the workflow ----------------------------------------------------------


def test_an_unknown_ai_name_becomes_a_canonical_concept_with_its_other_names(kb, make_pipeline, web):
    forget(kb, KAN)
    flow = ConceptWorkflow(kb, make_pipeline(wikimedia(web, "kan")), None)
    summary = LinkSummary()
    row = flow.topic_concept("Kolmogorov-Arnold network", flow.start_lookup("Kolmogorov-Arnold network"), summary)
    assert row.id == KAN and row.status == "canonical" and row.origin == "lookup"
    assert row.wikidata_url == f"https://www.wikidata.org/wiki/{KAN}"
    assert row.wikipedia_url == "https://en.wikipedia.org/wiki/Kolmogorov–Arnold_Networks"
    assert "Kolmogorov-Arnold Networks" in kb.concepts.aliases(KAN)
    assert [r.url.params["action"] for r in web.requests if r.url.host == wikidata.HOST] == [
        "wbsearchentities", "wbgetentities"]


def test_a_name_is_looked_up_once(kb, make_pipeline, web):
    forget(kb, KAN)
    flow = ConceptWorkflow(kb, make_pipeline(wikimedia(web, "kan")), None)
    flow.topic_concept("Kolmogorov-Arnold network", flow.start_lookup("Kolmogorov-Arnold network"), LinkSummary())
    sent = len(web.requests)
    assert flow.start_lookup("Kolmogorov-Arnold network") is None, "known now"
    assert len(web.requests) == sent


def test_a_name_that_only_means_people_and_places_is_not_a_concept(kb, make_pipeline, web):
    flow = ConceptWorkflow(kb, make_pipeline(wikimedia(web, "mamba", redirects=False)), None)
    row = flow.topic_concept("Mamba", flow.start_lookup("Mamba"), LinkSummary())
    assert row is None
    assert kb.concept_lookup_cached("Mamba", 86400)[0], "the miss is remembered"
    assert flow.start_lookup("Mamba") is None, "not asked again for 30 days"


def test_a_paper_with_the_same_name_is_not_taken_for_the_concept(kb, make_pipeline, web):
    forget(kb, KAN)
    flow = ConceptWorkflow(kb, make_pipeline(web), None)
    items = wikidata.parse_entities(recording("wikidata_entities_kan.json"))
    paper = [i for i in items if i.id == KAN_PAPER]
    assert flow._accept(paper[0].label, paper, LinkSummary()) is None


def test_wikimedia_429_is_reported_and_backed_off(kb, make_pipeline, web, db):
    web.add(wikidata.API_URL, httpx.Response(429, text=recording("wikimedia_429.txt")))
    flow = ConceptWorkflow(kb, make_pipeline(web), None)
    summary = LinkSummary()
    row = flow.topic_concept("Mamba", flow.start_lookup("Mamba"), summary)
    assert row is None
    assert any("Wikidata" in p and "slow down" in p for p in summary.problems)
    assert fetch_state.host_row(db.conn, wikidata.HOST)["backoff_level"] == 1
    assert not kb.concept_lookup_cached("Mamba", 86400)[0], "not remembered: asked again later"


def test_a_topic_nobody_knows_becomes_provisional_when_the_sources_use_it(kb, make_pipeline, web, db):
    web.add(wikidata.API_URL, lambda req: httpx.Response(200, text='{"search": []}'))  # Wikidata's empty answer
    pid = paths.create(db.conn, "p").id
    kb.store_documents([SourceDocument(kind="paper", title="Cascades", url="https://arxiv.org/abs/2405.19261",
                                       publisher="arXiv", identifiers=[("arxiv", "2405.19261")],
                                       abstract="Speculative cascades combine a deferral rule with drafting.")],
                       pid, "search")
    flow = ConceptWorkflow(kb, make_pipeline(web), None)
    summary = LinkSummary()
    row = flow.topic_concept("speculative cascades", flow.start_lookup("speculative cascades"), summary)
    assert row.id == "vs:speculative-cascades" and row.status == "provisional"
    assert summary.new_concepts == ["vs:speculative-cascades"]
    assert kb.documents_mentioning(row.id), "backed by the paper that uses it"


def test_a_topic_the_sources_never_use_is_not_invented(kb, make_pipeline, web):
    web.add(wikidata.API_URL, lambda req: httpx.Response(200, text='{"search": []}'))
    flow = ConceptWorkflow(kb, make_pipeline(web), None)
    assert flow.topic_concept("quantum origami", flow.start_lookup("quantum origami"), LinkSummary()) is None
    assert kb.concepts.get("vs:quantum-origami") is None


# -- AI close calls ---------------------------------------------------------------------------


def _close_call_setup(db, kb, monkeypatch):
    pid = paths.create(db.conn, "nets").id
    kb.store_documents([SourceDocument(kind="paper", title="Networks", url="https://arxiv.org/abs/2401.00007",
                                       publisher="arXiv", identifiers=[("arxiv", "2401.00007")],
                                       abstract="We compare a CNN with a recurrent neural network.")], pid, "search")
    monkeypatch.setattr(kb, "_similarity", lambda chunk, cands: {c.id: 0.5 for c in cands})
    return pid


def test_close_calls_go_to_the_ai_in_one_batch_and_are_remembered(db, kb, monkeypatch):
    pid = _close_call_setup(db, kb, monkeypatch)
    fake = FakeGemini([{"choices": [{"item": 1, "concept": CONV}]}])
    ai = AIClient(Settings(home=None, gemini_api_key="k"), create=fake)
    summary = ConceptWorkflow(kb, None, ai).link(path_id=pid)
    assert summary.asked == 1 and CONV in summary.concepts
    prompt = fake.calls[0]["contents"]
    assert f"{CONV}: convolutional neural network" in prompt and f"{CELL}: cellular neural network" in prompt
    assert '"CNN" in [S1]' in prompt and "none: none of these" in prompt

    db.conn.execute("UPDATE chunks SET linked_at = NULL")
    ConceptWorkflow(kb, None, ai).link(path_id=pid)
    assert len(fake.calls) == 1, "the same close call is never paid for twice"


def test_an_invented_id_is_rejected_and_asked_again(db, kb, monkeypatch):
    pid = _close_call_setup(db, kb, monkeypatch)
    fake = FakeGemini([{"choices": [{"item": 1, "concept": "Q42"}]}, {"choices": [{"item": 1, "concept": "none"}]}])
    ai = AIClient(Settings(home=None, gemini_api_key="k"), create=fake)
    summary = ConceptWorkflow(kb, None, ai).link(path_id=pid)
    assert len(fake.calls) == 2 and "'Q42' is not one of its options" in fake.calls[1]["contents"]
    assert CONV not in summary.concepts and CELL not in summary.concepts, "'none': left unlinked"


def test_without_ai_close_calls_stay_unlinked(db, kb, monkeypatch):
    pid = _close_call_setup(db, kb, monkeypatch)
    summary = ConceptWorkflow(kb, None, AIClient(Settings(home=None))).link(path_id=pid)
    assert summary.skipped == 1 and summary.asked == 0 and summary.problems == []

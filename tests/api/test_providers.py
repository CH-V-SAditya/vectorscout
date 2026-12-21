"""Phase 2 API tests: arXiv, Semantic Scholar and Hugging Face against recorded responses.

Recordings in tests/api/recordings are real responses saved on 2026-12-20
(arXiv search, the empty weekend arXiv RSS feed, Hugging Face Daily Papers,
and Semantic Scholar's 429 from its shared public pool). Samples in
tests/fixtures are hand-written in each provider's documented format where a
real response could not be recorded. No test here sends a network request.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from vectorscout.fetch.adapters import arxiv, hf_papers, semantic_scholar
from vectorscout.fetch.http import HttpClient
from vectorscout.fetch.limiter import HostLimiter
from vectorscout.fetch.pipeline import FetchPipeline, limit_intervals
from vectorscout.storage.db import Database
from vectorscout.storage.repos import fetch_state

from conftest import FakeClock, FakeWeb, all_sources, fetch_log, host_row, recording


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "v.db")
    _ = database.conn  # open and migrate
    yield database
    database.close()


@pytest.fixture
def make_pipeline(db, clock):
    made = []

    def make(web: FakeWeb, s2_key: str | None = None, now=None) -> FetchPipeline:
        # sources are installed due at SQLite's real "now"; pin unpolled ones to the past so the fixed
        # test dates find them due whatever today's date is (as tests/unit/test_feeds.py does)
        db.conn.execute("UPDATE sources SET next_poll_at = '2000-01-01T00:00:00.000Z' WHERE last_polled_at IS NULL")
        limiter = HostLimiter(db.path, clock_ms=clock, sleep=clock.sleep, jitter_ms=lambda: 0,
                              intervals=limit_intervals(s2_key))
        http = HttpClient(limiter, transport=web.transport, log=lambda **kw: fetch_state.log_fetch(limiter.conn, **kw))
        pipe = FetchPipeline(http, db, s2_api_key=s2_key,
                             now=now or (lambda: datetime(2026, 12, 21, 12, tzinfo=UTC)))
        made.append(pipe)
        return pipe

    yield make
    for pipe in made:
        pipe.close()


# -- adapters on recorded responses -------------------------------------------------


def test_arxiv_search_recording_parses_to_cited_papers():
    docs = arxiv.parse_api(recording("arxiv_search_quantization.xml"))
    assert len(docs) == 8
    for d in docs:
        ident = d.identifier("arxiv")
        assert ident and "v" not in ident.split(".")[-1], "IDs are stored without version"
        assert d.url == f"https://arxiv.org/abs/{ident}", "arXiv links point to abstract pages"
        assert d.title and d.abstract and d.published_at and d.authors and d.publisher == "arXiv"
    assert docs[0].title.startswith("Compensate Quantization Errors+")
    assert docs[0].tags[0] == "cs.CL", "primary category first"


def test_arxiv_rss_keeps_new_and_cross_listed_but_skips_replacements():
    docs = arxiv.parse_rss(recording("arxiv_rss_sample.xml"))
    assert [d.identifier("arxiv") for d in docs] == ["2612.00001", "2612.00002"]
    assert docs[0].abstract.startswith("We study how retrieval")
    assert docs[0].authors == ["Ada Example", "Bo Sample"]
    assert docs[0].published_at == "2026-12-21T05:00:00.000Z"
    assert arxiv.parse_rss(recording("arxiv_rss_cs_AI.xml")) == [], "the real weekend feed is empty"


def test_hugging_face_daily_papers_recording():
    docs = hf_papers.parse(recording("hf_daily_papers.json"))
    assert len(docs) == 5
    assert docs[0].identifier("arxiv") == "2612.23707"
    assert docs[0].url == "https://arxiv.org/abs/2612.23707"
    assert docs[0].authors[0] == "Mickel Liu" and docs[0].abstract


def test_semantic_scholar_keeps_only_citable_papers():
    docs = semantic_scholar.parse_search(recording("s2_search_sample.json"))
    assert [d.title for d in docs] == ["Compensate Quantization Errors+: Quantized Models Are Inquisitive Learners",
                                       "Integer Quantization for Efficient Neural Network Inference"]
    assert docs[0].url == "https://arxiv.org/abs/2407.15508"
    assert docs[1].url == "https://doi.org/10.1109/EXAMPLE.2021.0001" and docs[1].published_at.startswith("2021")


def test_invalid_payloads_raise_adapter_errors():
    from vectorscout.fetch.adapters.base import AdapterError

    with pytest.raises(AdapterError):
        arxiv.parse_api("<not xml")
    with pytest.raises(AdapterError):
        semantic_scholar.parse_search("{")
    with pytest.raises(AdapterError):
        hf_papers.parse('{"not": "a list"}')


# -- the pipeline over HTTP -----------------------------------------------------------


def test_search_asks_each_provider_once_with_the_right_request(make_pipeline, web, db):
    results = make_pipeline(web).search_papers("quantization")
    assert {r.provider: len(r.documents) for r in results} == {"arxiv": 8, "semantic_scholar": 2}
    arxiv_req = next(r for r in web.requests if r.url.host == "export.arxiv.org")
    assert arxiv_req.url.params["search_query"] == 'all:"quantization"'
    assert int(arxiv_req.url.params["max_results"]) >= 20, "many results per request"
    s2_req = next(r for r in web.requests if r.url.host == "api.semanticscholar.org")
    assert s2_req.url.params["fields"] == semantic_scholar.FIELDS
    assert "x-api-key" not in s2_req.headers
    for req in web.requests:
        assert req.headers["user-agent"].startswith("VectorScout/")
    assert {r["host"] for r in fetch_log(db.conn)} == {"export.arxiv.org", "api.semanticscholar.org"}


def test_semantic_scholar_key_is_sent_and_raises_the_rate(make_pipeline, web, db):
    make_pipeline(web, s2_key="k123").search_papers("quantization", providers=("semantic_scholar",))
    assert web.requests[0].headers["x-api-key"] == "k123"
    assert host_row(db.conn, "api.semanticscholar.org")["min_interval_ms"] == 1000


def test_repeated_arxiv_searches_keep_the_3_second_gap(make_pipeline, web, clock):
    pipe = make_pipeline(web)
    for topic in ("a", "b", "c"):
        pipe.search_papers(topic, providers=("arxiv",))
    times = [t for host, t in web.request_times if host == "export.arxiv.org"]
    assert len(times) == 3
    assert all(b - a >= 3000 for a, b in zip(times, times[1:], strict=False))


def test_429_from_the_shared_pool_backs_off_and_is_reported(make_pipeline, db, clock):
    web = FakeWeb(clock)
    web.add("https://export.arxiv.org/api/query", httpx.Response(200, text=recording("arxiv_search_quantization.xml")))
    web.add("https://api.semanticscholar.org/graph/v1/paper/search",
            httpx.Response(429, text=recording("s2_search_429.json")))
    results = {r.provider: r for r in make_pipeline(web).search_papers("quantization")}
    assert len(results["arxiv"].documents) == 8, "one provider failing does not stop the other"
    assert "Semantic Scholar asked us to slow down" in results["semantic_scholar"].problem
    row = host_row(db.conn, "api.semanticscholar.org")
    assert row["backoff_level"] == 1 and row["backoff_until_ms"] > clock()
    # During the backoff the host is not asked at all.
    before = len(web.requests)
    again = make_pipeline(web).search_papers("other", providers=("semantic_scholar",))
    assert again[0].problem and len(web.requests) == before


def test_503_with_retry_after_is_honoured(make_pipeline, db, clock):
    web = FakeWeb(clock).add("https://export.arxiv.org/api/query",
                             httpx.Response(503, headers={"Retry-After": "300"}))
    res = make_pipeline(web).search_papers("x", providers=("arxiv",))[0]
    assert "5 min" in res.problem
    assert host_row(db.conn, "arxiv.org")["backoff_until_ms"] == clock() + 300_000


@pytest.mark.parametrize("error, text", [
    (httpx.ReadTimeout("slow"), "timed out"),
    (httpx.ConnectError("offline"), "network error"),
])
def test_timeouts_and_network_errors_are_reported_and_logged(make_pipeline, db, clock, error, text):
    web = FakeWeb(clock).add("https://export.arxiv.org/api/query", error)
    res = make_pipeline(web).search_papers("x", providers=("arxiv",))[0]
    assert "arXiv could not be reached" in res.problem and text in res.problem
    log = fetch_log(db.conn)
    assert log[-1]["status"] is None and log[-1]["error"]


def test_unexpected_status_is_a_problem_not_a_crash(make_pipeline, clock):
    web = FakeWeb(clock).add("https://export.arxiv.org/api/query", httpx.Response(500))
    assert "HTTP 500" in make_pipeline(web).search_papers("x", providers=("arxiv",))[0].problem


# -- scheduled polling: conditional requests and 304 --------------------------------------


def test_poll_due_uses_conditional_requests_and_handles_304(make_pipeline, db, clock):
    rss = recording("arxiv_rss_sample.xml")
    hf = recording("hf_daily_papers.json")
    web = FakeWeb(clock)
    web.add("https://rss.arxiv.org/rss/cs.AI",
            httpx.Response(200, text=rss, headers={"ETag": '"v1"', "Cache-Control": "max-age=86399"}),
            lambda req: httpx.Response(304) if req.headers.get("if-none-match") == '"v1"' else httpx.Response(500))
    for cat in ("cs.LG", "cs.CL"):
        web.add(f"https://rss.arxiv.org/rss/{cat}", httpx.Response(200, text=recording("arxiv_rss_cs_AI.xml")))
    web.add("https://huggingface.co/api/daily_papers", httpx.Response(200, text=hf, headers={"ETag": "W/1"}))
    day1 = datetime(2026, 12, 21, 12, tzinfo=UTC)
    pipe = make_pipeline(web, now=lambda: day1)

    papers = {"arXiv cs.AI", "arXiv cs.LG", "arXiv cs.CL", "Hugging Face Daily Papers"}  # blogs: test_feeds.py
    report = pipe.poll_due(only=papers)
    assert set(report.polled) == papers and report.skipped == []
    assert len(report.documents) == 2 + 5
    arxiv_times = [t for host, t in web.request_times if host == "rss.arxiv.org"]
    assert all(b - a >= 3000 for a, b in zip(arxiv_times, arxiv_times[1:], strict=False)), "one arXiv queue"

    assert pipe.poll_due(now=day1 + timedelta(hours=2), only=papers).polled == [], "nothing is due again"
    day2 = day1 + timedelta(days=1, minutes=1)
    clock.advance(86_460)
    report2 = pipe.poll_due(now=day2, only={"arXiv cs.AI"})
    assert report2.not_modified == ["arXiv cs.AI"] and report2.documents == []
    last = [r for r in web.requests if r.url.path == "/rss/cs.AI"][-1]
    assert last.headers["if-none-match"] == '"v1"'
    row = db.conn.execute("SELECT * FROM sources WHERE name = 'arXiv cs.AI'").fetchone()
    assert row["last_status"] == 304 and row["etag"] == '"v1"'


def test_repeated_failures_pause_a_source(make_pipeline, db, clock):
    web = FakeWeb(clock).add("https://huggingface.co/api/daily_papers", httpx.Response(500))
    when = datetime(2026, 12, 21, tzinfo=UTC)
    pipe = make_pipeline(web)
    for i in range(5):
        clock.advance(10)
        pipe.poll_due(now=when + timedelta(days=i), only={"Hugging Face Daily Papers"})
    row = db.conn.execute("SELECT * FROM sources WHERE name = 'Hugging Face Daily Papers'").fetchone()
    assert row["failure_count"] == 5 and row["state"] == "paused"


def test_default_sources_and_limits_are_installed(db):
    names = {r["name"] for r in all_sources(db.conn)}
    assert {"MarkTechPost", "KDnuggets", "Hugging Face Blog", "OpenAI News", "Ahead of AI",
            "arXiv cs.AI", "arXiv cs.LG", "arXiv cs.CL", "Hugging Face Daily Papers"} == names
    assert host_row(db.conn, "arxiv.org")["min_interval_ms"] == 3000
    assert all(r["poll_interval_s"] >= 3600 for r in all_sources(db.conn))


def test_fake_clock_helper_is_sane():
    c = FakeClock(0)
    c.sleep(1.5)
    assert c() == 1500 and c.sleeps == [1.5]

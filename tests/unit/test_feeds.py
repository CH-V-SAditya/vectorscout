"""Phase 4 unit tests: feeds, discovery, robots.txt, polling, stories and pruning (PLAN.md Phase 4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from vectorscout.fetch import discovery, robots
from vectorscout.fetch.adapters import feeds, wordpress
from vectorscout.fetch.adapters.base import AdapterError, SourceDocument
from vectorscout.fetch.http import HttpClient
from vectorscout.fetch.limiter import HostLimiter
from vectorscout.fetch.pipeline import FetchPipeline, limit_intervals
from vectorscout.knowledge import stories
from vectorscout.knowledge.api import KnowledgeAPI
from vectorscout.storage.db import Database
from vectorscout.storage.repos import fetch_state
from vectorscout.storage.repos.stories import FeedDocument, StorySignals

from conftest import FakeWeb, HashingEmbedder, recording

ATOM = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Lab Notes</title><link href="https://lab.example/"/>
<entry><title>Sparse attention, explained</title><link href="/posts/sparse"/><id>tag:lab.example,2026:1</id>
<updated>2026-12-19T10:00:00Z</updated><summary>How sparse attention cuts memory.</summary>
<content type="html">&lt;p&gt;Sparse attention keeps only some token pairs.&lt;/p&gt;
&lt;p&gt;It cuts memory a lot.&lt;/p&gt;</content>
<author><name>Ada</name></author></entry></feed>"""

BROKEN = """<?xml version="1.0"?><rss version="2.0"><channel><title>Broken & Co</title>
<item><title>First post</title><link>https://broken.example/1</link><description>Fine.</description></item>
<item><title>Second post <b>bold</title><link>https://broken.example/2</link>"""


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "v.db")
    _ = database.conn
    yield database
    database.close()


@pytest.fixture
def make_pipeline(db, clock):
    made = []

    def make(web: FakeWeb, now=None) -> FetchPipeline:
        # A new source is due from SQLite's real clock; pin unpolled ones to a fixed past time so the
        # tests' fake clock (2026-12-20 12:00 UTC) finds them due whatever today's date is.
        db.conn.execute("UPDATE sources SET next_poll_at = '2026-01-01T00:00:00.000Z' WHERE last_polled_at IS NULL")
        limiter = HostLimiter(db.path, clock_ms=clock, sleep=clock.sleep, jitter_ms=lambda: 0,
                              intervals=limit_intervals(None))
        http = HttpClient(limiter, transport=web.transport, log=lambda **kw: fetch_state.log_fetch(limiter.conn, **kw))
        pipe = FetchPipeline(http, db, now=now or (lambda: datetime(2026, 12, 20, 12, tzinfo=UTC)))
        made.append(pipe)
        return pipe

    yield make
    for pipe in made:
        pipe.close()


# -- feed parsing ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["marktechpost", "kdnuggets", "hf_blog", "openai", "ahead_of_ai"])
def test_every_default_blog_feed_parses_to_citable_items(name):
    feed = feeds.parse(recording(f"feed_{name}.xml"))
    assert len(feed.documents) == 3 and feed.kind == "rss"
    for doc in feed.documents:
        assert doc.kind == "blog_post" and doc.title and doc.url.startswith("https://")
        assert doc.published_at and doc.published_at.startswith("2026-")
        assert doc.identifiers[0][0] == "guid" and doc.identifiers[0][1]


def test_atom_feeds_resolve_relative_links_and_strip_html():
    feed = feeds.parse(ATOM, base_url="https://lab.example/")
    doc = feed.documents[0]
    assert feed.kind == "atom" and feed.title == "Lab Notes"
    assert doc.url == "https://lab.example/posts/sparse" and doc.authors == ["Ada"]
    assert doc.abstract == "How sparse attention cuts memory."
    assert "<p>" not in doc.text and "cuts memory a lot" in doc.text
    assert doc.published_at == "2026-12-19T10:00:00.000Z"


def test_a_malformed_feed_still_yields_what_can_be_read():
    feed = feeds.parse(BROKEN)
    assert [d.title for d in feed.documents][:1] == ["First post"]


def test_html_and_empty_text_are_not_feeds():
    with pytest.raises(AdapterError):
        feeds.parse("<html><body>Not a feed</body></html>")
    with pytest.raises(AdapterError):
        feeds.parse("   ")
    assert feeds.looks_like_feed(recording("feed_openai.xml")) and not feeds.looks_like_feed("<html></html>")


def test_items_without_a_link_are_dropped():
    text = '<rss version="2.0"><channel><title>x</title><item><title>No link</title></item></channel></rss>'
    assert feeds.parse(text).documents == []


def test_very_long_posts_are_capped_for_indexing():
    doc = SourceDocument(kind="blog_post", title="t", url="https://x.example/1", publisher="x",
                         body_text="word " * 10_000)
    assert len(doc.lead.split()) == 3000 and len(doc.text.split()) == 10_000


def test_wordpress_posts_parse():
    text = ('[{"id": 7, "date_gmt": "2026-12-19T08:00:00", "link": "https://wp.example/p7",'
            ' "title": {"rendered": "A &amp; B"}, "excerpt": {"rendered": "<p>Short.</p>"},'
            ' "content": {"rendered": "<p>Long body.</p>"}}]')
    [doc] = wordpress.parse_posts(text, "WP Example")
    assert doc.title == "A & B" and doc.abstract == "Short." and doc.body_text == "Long body."
    assert doc.published_at == "2026-12-19T08:00:00.000Z" and doc.identifiers == [("wp", "wp.example:7")]
    with pytest.raises(AdapterError):
        wordpress.parse_posts("{}", "x")


# -- discovery ------------------------------------------------------------------------------


def test_feed_links_come_from_the_page_head_without_comment_feeds():
    html = ('<head><link rel="alternate" type="application/rss+xml" href="/comments/feed/">'
            '<link rel="alternate" type="application/atom+xml" href="https://other.example/atom.xml">'
            '<link rel="alternate" type="application/rss+xml" href="/feed/"><link rel="stylesheet" href="/x.css">'
            '</head>')
    assert discovery.feed_links(html, "https://site.example/blog/") == [
        "https://site.example/feed/", "https://other.example/atom.xml"]


def test_common_paths_and_presets():
    urls = discovery.candidate_urls("https://site.example/blog")
    assert urls[0] == "https://site.example/blog/feed" and "https://site.example/feed.xml" in urls
    assert discovery.normalize_site("kdnuggets.com") == "https://kdnuggets.com"
    assert discovery.preset("BAIR") == ("BAIR Blog", "https://bair.berkeley.edu/blog/feed.xml")


# -- robots.txt ---------------------------------------------------------------------------------


def test_robots_rules_follow_rfc_9309():
    rules = robots.Rules(200, "User-agent: *\nDisallow: /private/\nCrawl-delay: 5\n")
    assert rules.allows("https://s.example/feed") and not rules.allows("https://s.example/private/feed")
    assert rules.crawl_delay_ms() == 5000
    assert robots.Rules(403).allows("https://s.example/anything"), "4xx: no rules apply"
    assert not robots.Rules(503).allows("https://s.example/feed") and robots.Rules(None).unreachable
    assert robots.Rules(200, recording("robots_ahead_of_ai.txt")).allows("https://magazine.sebastianraschka.com/feed")


# -- polling ------------------------------------------------------------------------------------


def _only(pipe, names, now):
    return pipe.poll_due(now=now, only=set(names))


def test_polling_respects_intervals_max_age_and_the_one_hour_floor(make_pipeline, db, clock):
    web = FakeWeb(clock)
    web.add("https://www.marktechpost.com/robots.txt", httpx.Response(403))
    web.add("https://www.marktechpost.com/feed/", httpx.Response(
        200, text=recording("feed_marktechpost.xml"), headers={"Cache-Control": "max-age=36000", "ETag": '"m1"'}))
    web.add("https://openai.com/robots.txt", httpx.Response(200, text=recording("robots_openai.txt")))
    web.add("https://openai.com/news/rss.xml", httpx.Response(200, text=recording("feed_openai.xml"),
                                                              headers={"Cache-Control": "public, max-age=0"}))
    now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    pipe = make_pipeline(web, now=lambda: now)
    report = _only(pipe, ["MarkTechPost", "OpenAI News"], now)
    assert sorted(report.polled) == ["MarkTechPost", "OpenAI News"] and len(report.documents) == 6
    rows = {r["name"]: r for r in db.conn.execute("SELECT * FROM sources")}
    assert rows["MarkTechPost"]["next_poll_at"].startswith("2026-12-20T22:00"), "max-age 10 h beats the 4 h interval"
    assert rows["OpenAI News"]["next_poll_at"].startswith("2026-12-20T18:00"), "max-age 0: the 6 h interval"
    assert _only(pipe, ["MarkTechPost", "OpenAI News"], now + timedelta(hours=5)).polled == []
    robots_requests = [r for r in web.requests if r.url.path == "/robots.txt"]
    assert len(robots_requests) == 2
    _only(pipe, ["OpenAI News"], now + timedelta(hours=7))
    assert len([r for r in web.requests if r.url.path == "/robots.txt"]) == 2, "robots.txt is kept for a day"


def test_a_feed_robots_txt_disallows_is_skipped(make_pipeline, db, clock):
    web = FakeWeb(clock)
    web.add("https://www.kdnuggets.com/robots.txt", httpx.Response(200, text="User-agent: *\nDisallow: /feed\n"))
    web.add("https://www.kdnuggets.com/feed", httpx.Response(200, text=recording("feed_kdnuggets.xml")))
    pipe = make_pipeline(web)
    report = pipe.poll_due(only={"KDnuggets"})
    assert report.blocked == ["KDnuggets"] and report.documents == []
    assert [r.url.path for r in web.requests] == ["/robots.txt"]


def test_unreachable_robots_txt_means_try_later(make_pipeline, db, clock):
    web = FakeWeb(clock)
    web.add("https://www.kdnuggets.com/robots.txt", httpx.Response(500))
    pipe = make_pipeline(web)
    report = pipe.poll_due(only={"KDnuggets"})
    assert report.polled == [] and "robots.txt could not be read" in report.problems[0]
    assert not any(r.url.path == "/feed" for r in web.requests)


def test_a_429_from_a_blog_backs_off_that_host_only(make_pipeline, db, clock):
    web = FakeWeb(clock)
    web.add("https://www.kdnuggets.com/robots.txt", httpx.Response(404))
    web.add("https://www.kdnuggets.com/feed", httpx.Response(429, headers={"Retry-After": "7200"}))
    web.add("https://openai.com/robots.txt", httpx.Response(404))
    web.add("https://openai.com/news/rss.xml", httpx.Response(200, text=recording("feed_openai.xml")))
    now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    pipe = make_pipeline(web, now=lambda: now)
    report = pipe.poll_due(now=now, only={"KDnuggets", "OpenAI News"})
    assert report.polled == ["OpenAI News"] and any("KDnuggets asked us to slow down" in p for p in report.problems)
    row = db.conn.execute("SELECT next_poll_at, failure_count FROM sources WHERE name = 'KDnuggets'").fetchone()
    assert row["next_poll_at"] >= "2026-12-20T14:00" and row["failure_count"] == 1


# -- stories ------------------------------------------------------------------------------------


def fd(i: int, title: str, weight: float = 1.0) -> FeedDocument:
    return FeedDocument(i, title, "blog_post", "2026-12-19T10:00:00.000Z", "2026-12-19T10:00:00.000Z", weight, 1, 0)


def test_near_duplicates_merge_and_close_stories_build_on_earlier_ones():
    # a~b 0.96 (same news); a~W 0.85 (builds on W); c~W 0.996 (joins W); d unrelated
    a, b, c, d = [1.0, 0.0, 0.0], [0.96, 0.0, 0.28], [0.8, 0.6, 0.0], [0.0, 0.0, 1.0]
    docs = [fd(1, "OpenAI ships model X"), fd(2, "Model X is here", weight=1.5), fd(3, "Model X gets a patch"),
            fd(4, "Unrelated tooling news")]
    grouping = stories.group(docs, {1: a, 2: b, 3: c, 4: d}, existing=[(77, "Model W announced", [0.85, 0.5268, 0.0])])
    titles = [[x.title for x in s.documents] for s in grouping.new]
    assert ["OpenAI ships model X", "Model X is here"] in titles, "same news from two sources is one story"
    merged = next(s for s in grouping.new if len(s.documents) == 2)
    assert merged.lead.title == "Model X is here", "the strongest source leads"
    assert grouping.joins == {77: [docs[2]]}, "≥ 0.90 to an earlier story joins it"
    assert merged.follows == 77, "0.80–0.90 to an earlier story builds on it"
    assert next(s for s in grouping.new if s.documents[0].id == 4).follows is None


def test_without_vectors_only_identical_titles_merge():
    grouping = stories.group([fd(1, "Model X released!"), fd(2, "model x released"), fd(3, "Something else")], {},
                             existing=[])
    assert [len(s.documents) for s in grouping.new] == [2, 1]


def sig(sid, sources=1, weight=1.0, upvotes=0, latest="2026-12-20T08:00:00.000Z", names=("A",)):
    return StorySignals(sid, sources, weight, upvotes, latest, names)


def test_ranking_prefers_coverage_weight_votes_and_recency_and_mixes_sources():
    now = datetime(2026, 12, 20, 9, tzinfo=UTC)
    signals = {1: sig(1), 2: sig(2, sources=3), 3: sig(3, weight=1.5), 4: sig(4, latest="2026-12-18T10:00:00.000Z"),
               5: sig(5, upvotes=40)}
    order = stories.rank(signals, now, 48, per_source=10)
    assert order[0] == 2 and order[-1] == 4
    same = {i: sig(i, weight=2.0 - i / 10, names=("Feed",)) for i in range(1, 6)} | {9: sig(9, names=("Other",))}
    assert stories.rank(same, now, 48)[:3] == [1, 2, 9], "at most two from one source before the others"


# -- storage: sources, vectors on use, pruning ------------------------------------------------------


@pytest.fixture
def kb(db):
    return KnowledgeAPI(db, HashingEmbedder())


def paper(n: int) -> SourceDocument:
    return SourceDocument(kind="paper", title=f"Paper {n}", url=f"https://arxiv.org/abs/2612.{n:05d}",
                          publisher="arXiv", abstract=f"Abstract {n}.", identifiers=[("arxiv", f"2612.{n:05d}")])


def source_id(kb, name):
    return kb.db.conn.execute("SELECT id FROM sources WHERE name = ?", (name,)).fetchone()[0]


def test_one_document_records_every_source_that_carried_it(kb):
    arxiv, hf = source_id(kb, "arXiv cs.AI"), source_id(kb, "Hugging Face Daily Papers")
    voted = paper(1)
    voted.upvotes = 12
    kb.store_feed_items([(arxiv, paper(1)), (hf, voted)])
    rows = kb.db.conn.execute("SELECT source_id, upvotes FROM document_sources").fetchall()
    assert sorted(tuple(r) for r in rows) == sorted([(arxiv, None), (hf, 12)])
    assert kb.db.conn.execute("SELECT count(*) FROM documents").fetchone()[0] == 1


def test_feed_items_are_keyword_indexed_and_embedded_on_first_use(kb):
    arxiv = source_id(kb, "arXiv cs.AI")
    [res] = kb.store_feed_items([(arxiv, paper(2))]).values()
    conn = kb.db.conn
    assert conn.execute("SELECT count(*) FROM chunk_vectors").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM chunks_fts WHERE chunks_fts MATCH 'abstract'").fetchone()[0] == 1
    path = conn.execute("INSERT INTO paths (name) VALUES ('p') RETURNING id").fetchone()[0]
    kb.link_documents(path, res.ids, "search")
    assert conn.execute("SELECT count(*) FROM chunk_vectors").fetchone()[0] == 1, "joining a path embeds it"


def test_unused_arxiv_list_papers_are_pruned_after_30_days(kb):
    conn = kb.db.conn
    arxiv, hf = source_id(kb, "arXiv cs.AI"), source_id(kb, "Hugging Face Daily Papers")
    kb.store_feed_items([(arxiv, paper(3)), (arxiv, paper(4)), (arxiv, paper(5)), (hf, paper(5)), (arxiv, paper(6))])
    ids = {r[1]: r[0] for r in conn.execute("SELECT id, title FROM documents")}
    path = conn.execute("INSERT INTO paths (name) VALUES ('p') RETURNING id").fetchone()[0]
    kb.link_documents(path, [ids["Paper 4"]], "search")
    conn.execute("UPDATE documents SET fetched_at = '2026-10-01T00:00:00.000Z' WHERE title <> 'Paper 6'")
    assert kb.prune_feed_papers(30) == 1
    left = {r[0] for r in conn.execute("SELECT title FROM documents")}
    assert left == {"Paper 4", "Paper 5", "Paper 6"}, "used, carried by a curated source, or recent: kept"

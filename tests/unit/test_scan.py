"""Phase 4: `scan`, `focus` and `source` end to end, through the real shell (network, model and AI faked).

The feeds are real responses recorded on 2026-12-20 (trimmed to three items each);
the scan clock is fixed just after them so the 48-hour window does not drift.
"""

from __future__ import annotations

import httpx

from vectorscout.ai.client import AIUnavailable
from vectorscout.rendering.model import ItemList, Note, Table

from conftest import FakeClaude, FakeWeb, cards, feed_web, recording


def blocks(out, kind):
    return [b for b in out.blocks if isinstance(b, kind)]


def activity(out) -> str:
    return " ".join(n.text for n in blocks(out, Note))


def test_scan_polls_every_source_and_shows_three_to_five_cited_cards(scan_shell):
    ai = FakeClaude([cards])
    shell, buffer, web = scan_shell(ai=ai)
    step = shell.handle("scan").steps[0]
    assert step.status == "ok", step.message
    out = step.output
    shown = blocks(out, ItemList)[0].items
    assert 3 <= len(shown) <= 5
    assert len(ai.calls) == 1, "one batched AI call for the whole shortlist"
    assert all(i.label.startswith("Headline for") for i in shown)
    assert len(out.sources) == len(shown)
    for item, source in zip(shown, out.sources, strict=True):
        fields = dict(item.fields)
        assert fields["source"].startswith(f"[{source.id}]") and source.url.startswith("https://")
        assert source.date and fields["date"] == source.date
    assert "Low" not in " ".join(dict(i.fields).get("category", "") for i in shown[:3]), "important items first"
    hosts = web.hosts()
    for host in ("www.marktechpost.com", "www.kdnuggets.com", "openai.com", "magazine.sebastianraschka.com",
                 "huggingface.co", "rss.arxiv.org"):
        assert host in hosts
    assert "Checked 9 of 9 due sources" in activity(out)
    assert "Next:" in buffer.getvalue()


def test_a_second_scan_sends_no_requests_and_pays_for_nothing(scan_shell):
    ai = FakeClaude([cards])
    shell, _, web = scan_shell(ai=ai)
    first = shell.handle("scan").steps[0].output
    requests = len(web.requests)
    second = shell.handle("scan").steps[0].output
    assert len(web.requests) == requests, "no source is due again yet"
    assert len(ai.calls) == 1, "cards are stored with their stories"
    assert [i.label for i in blocks(second, ItemList)[0].items] == [i.label for i in blocks(first, ItemList)[0].items]
    assert "No source was due; used stored items" in activity(second)


def test_without_credentials_scan_still_lists_the_top_stories(scan_shell):
    def no_key(**kw):
        raise AIUnavailable("No Claude API credentials found. Run `ant auth login`, or set ANTHROPIC_API_KEY.")

    shell, _, _ = scan_shell(key=False, ai=no_key)
    out = shell.handle("scan").steps[0].output
    shown = blocks(out, ItemList)[0].items
    assert 3 <= len(shown) <= 5 and all(not i.label.startswith("Headline") for i in shown)
    assert any("Summaries skipped" in n.text for n in blocks(out, Note))


def test_the_same_paper_from_two_sources_is_one_story(scan_shell):
    shell, _, _ = scan_shell()
    shell.handle("scan")
    conn = shell.db.conn
    shared = conn.execute("SELECT document_id FROM document_sources GROUP BY document_id "
                          "HAVING count(*) > 1").fetchall()
    for (doc_id,) in shared:
        assert conn.execute("SELECT count(*) FROM story_documents WHERE document_id = ?", (doc_id,)).fetchone()[0] <= 1
    assert conn.execute("SELECT count(*) FROM story_documents").fetchone()[0] == conn.execute(
        "SELECT count(DISTINCT document_id) FROM story_documents").fetchone()[0], "a document is in one story"


def test_feed_items_get_vectors_only_when_used(scan_shell):
    shell, _, _ = scan_shell()
    shell.handle("scan")
    conn = shell.db.conn
    old = conn.execute("SELECT id FROM documents WHERE title LIKE 'Understanding Positional Embeddings%'").fetchone()
    assert old is not None, "an older post is stored and keyword-searchable"
    assert conn.execute("SELECT count(*) FROM chunks c JOIN chunk_vectors v ON v.chunk_id = c.id "
                        "WHERE c.document_id = ?", (old[0],)).fetchone()[0] == 0, "but not embedded until used"


def test_focus_keeps_only_items_about_the_topic(scan_shell):
    shell, _, _ = scan_shell()
    out = shell.handle('focus "mixture of experts"').steps[0].output
    shown = blocks(out, ItemList)[0].items
    assert 1 <= len(shown) <= 5
    docs = {s.title for s in out.sources}
    assert any("Mixture of Experts" in t for t in docs)
    assert 'about "mixture of experts"' in activity(out)


def test_focus_never_pads_with_unrelated_items(scan_shell):
    ai = FakeClaude([cards])
    shell, _, _ = scan_shell(ai=ai)
    step = shell.handle('focus "protein folding"').steps[0]
    assert step.status == "ok"
    assert not blocks(step.output, ItemList) and step.output.sources == []
    assert "mentions" in blocks(step.output, Note)[0].text and ai.calls == []
    assert step.output.suggestions == ['search "protein folding"']


def test_focus_matches_a_concept_by_its_other_names(scan_shell):
    shell, _, _ = scan_shell()
    out = shell.handle('focus "MoE"').steps[0].output
    assert any("Mixture of Experts" in s.title for s in out.sources), "MoE is an alias of mixture of experts"


def test_scan_week_is_planned(scan_shell):
    shell, buffer, web = scan_shell()
    step = shell.handle("scan week").steps[0]
    assert step.status == "failed" and "Phase 10" in buffer.getvalue()
    assert web.requests == []


# -- source add / list / remove ------------------------------------------------------------

SITE_HTML = """<!doctype html><html><head><title>Example AI</title>
<link rel="alternate" type="application/rss+xml" title="Comments" href="/comments/feed/">
<link rel="alternate" type="application/rss+xml" title="Example AI" href="/feed/">
</head><body>Hello</body></html>"""


def site_web(clock, robots: str = "User-agent: *\nDisallow: /private/\n") -> FakeWeb:
    web = FakeWeb(clock)
    web.add("https://example-ai.org/robots.txt", httpx.Response(200, text=robots))
    web.add("https://example-ai.org/", httpx.Response(200, text=SITE_HTML, headers={"content-type": "text/html"}))
    web.add("https://example-ai.org/feed/", httpx.Response(200, text=recording("feed_kdnuggets.xml"),
                                                          headers={"ETag": '"e1"'}))
    return web


def test_source_add_finds_the_feed_asks_and_follows(scan_shell, clock):
    shell, buffer, web = scan_shell(web=site_web(clock), confirm=[True])
    step = shell.handle("source add example-ai.org").steps[0]
    assert step.status == "ok", step.message
    question = shell.ui.questions[-1]
    assert "Follow KDnuggets" in question and "https://example-ai.org/feed/" in question
    assert "1. You" in question and "3. Cursor vs. GitHub Copilot" in question, "the latest three titles"
    assert "Following KDnuggets (example-ai.org). 3 items stored" in buffer.getvalue()
    row = shell.db.conn.execute("SELECT * FROM sources WHERE url = 'https://example-ai.org/feed/'").fetchone()
    assert row["kind"] == "rss" and row["etag"] == '"e1"' and row["state"] == "active"
    assert "comments" not in " ".join(str(r.url) for r in web.requests), "the comments feed is ignored"
    listing = shell.handle("source list").steps[0].output
    rows = blocks(listing, Table)[0].rows
    assert any(r[0] == "KDnuggets (example-ai.org)" and r[3] == "ok" and r[5] == "3" for r in rows)


def test_declining_follows_nothing(scan_shell, clock):
    shell, buffer, _ = scan_shell(web=site_web(clock), confirm=[False])
    shell.handle("source add https://example-ai.org")
    assert "Not followed." in buffer.getvalue()
    assert shell.db.conn.execute("SELECT count(*) FROM sources WHERE host = 'example-ai.org'").fetchone()[0] == 0


def test_robots_disallow_is_refused(scan_shell, clock):
    shell, buffer, web = scan_shell(web=site_web(clock, robots="User-agent: *\nDisallow: /\n"), confirm=[True])
    step = shell.handle("source add example-ai.org").steps[0]
    assert step.status == "failed" and "does not allow" in buffer.getvalue()
    assert [r.url.path for r in web.requests] == ["/robots.txt"], "nothing else is fetched"


def test_a_site_without_a_feed_is_reported(scan_shell, clock):
    web = FakeWeb(clock)
    web.add("https://plain.example/robots.txt", httpx.Response(404))
    web.add("https://plain.example/", httpx.Response(200, text="<html><head></head><body>No feed</body></html>"))
    shell, buffer, _ = scan_shell(web=web, confirm=[True])
    step = shell.handle("source add plain.example").steps[0]
    assert step.status == "failed" and "No RSS or Atom feed or WordPress API was found" in buffer.getvalue()


def test_source_remove_stops_polling_and_keeps_items(scan_shell):
    shell, buffer, web = scan_shell()
    shell.handle("scan")
    kept = shell.db.conn.execute("SELECT count(*) FROM document_sources ds JOIN sources s ON s.id = ds.source_id "
                                 "WHERE s.name = 'OpenAI News'").fetchone()[0]
    shell.handle("source remove openai news")
    assert "Stopped following OpenAI News" in buffer.getvalue()
    rows = blocks(shell.handle("source list").steps[0].output, Table)[0].rows
    assert not any(r[0].startswith("OpenAI News") for r in rows)
    assert kept > 0 and shell.db.conn.execute("SELECT count(*) FROM documents WHERE publisher = 'OpenAI News'"
                                              ).fetchone()[0] == kept
    assert shell.handle("source remove nothing-like-this").steps[0].status == "failed"


def test_source_commands_are_not_session_entries(scan_shell):
    shell, _, _ = scan_shell()
    shell.handle("session new s")
    shell.handle("source list")
    assert shell.db.conn.execute("SELECT count(*) FROM session_entries").fetchone()[0] == 0


def test_search_adds_stored_posts_on_the_topic(scan_shell, clock):
    web = feed_web(clock)
    web.add("https://export.arxiv.org/api/query", httpx.Response(200, text=recording("arxiv_search_quantization.xml")))
    web.add("https://api.semanticscholar.org/graph/v1/paper/search", httpx.Response(200, text='{"data": []}'))
    shell, _, _ = scan_shell(web=web, ai=FakeClaude([cards]))
    shell.handle("scan")
    shell.handle("path create moe")
    out = shell.handle('search "mixture of experts"').steps[0].output
    titles = [i.label for b in blocks(out, ItemList) for i in b.items]
    assert any("Mixture of Experts Explained" in t for t in titles), "the MarkTechPost post joins the path"
    assert "post from your sources added" in activity(out) or "posts from your sources added" in activity(out)
    assert blocks(out, ItemList)[0].title == "Papers and posts"

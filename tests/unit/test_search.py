"""Phase 2: the `search` command end to end, through the real shell (network, model and embedder faked)."""

from __future__ import annotations

import json

import httpx

from vectorscout.ai.client import AIUnavailable
from vectorscout.rendering.model import ItemList, Note, Paragraph
from vectorscout.syntax import parse_address

from conftest import FakeClaude, recording


def run(shell, line):
    return shell.handle(line)


def blocks(out, kind):
    return [b for b in out.blocks if isinstance(b, kind)]


def test_search_collects_papers_and_writes_one_cited_summary(search_shell, web, claude):
    shell, buffer = search_shell()
    run(shell, "path create quant")
    result = run(shell, 'search "quantization"')
    step = result.steps[0]
    assert step.status == "ok", step.message
    out = step.output
    assert len(claude.calls) == 1, "one AI call"
    assert blocks(out, Paragraph)[0].text.startswith("Quantization stores weights")
    papers = blocks(out, ItemList)[0].items
    assert len(papers) == 9, "8 from arXiv + 1 extra from Semantic Scholar (one was a duplicate)"
    assert [i.address for i in papers[:2]] == ["1", "2"]
    assert len(out.sources) == len(papers)
    assert all(s.url.startswith(("https://arxiv.org/abs/", "https://doi.org/")) for s in out.sources)
    activity = " ".join(n.text for n in blocks(out, Note))
    assert "Asked arXiv (8), Semantic Scholar (2)" in activity and "9 new papers stored" in activity
    text = buffer.getvalue()
    assert "Sources" in text and "https://arxiv.org/abs/2407.15508" in text
    assert out.suggestions == [], "foundation, learn and jargon are suggested only once they are built"
    assert "Next:" not in text.split("Search: quantization")[-1]


def test_searching_again_today_sends_no_requests(search_shell, web, claude):
    shell, _ = search_shell()
    run(shell, "path create quant")
    run(shell, 'search "quantization"')
    requests = len(web.requests)
    out = run(shell, 'search "Quantization "').steps[0].output
    assert len(web.requests) == requests, "an identical query within 24 hours is not sent again"
    assert "Reused today's results from arXiv, Semantic Scholar" in " ".join(n.text for n in blocks(out, Note))
    assert len(claude.calls) == 2, "the summary is still written (cached outputs arrive in Phase 7)"


def test_the_same_search_in_another_path_links_stored_papers_without_fetching(search_shell, web):
    shell, _ = search_shell()
    run(shell, "path create a")
    run(shell, 'search "quantization"')
    requests = len(web.requests)
    run(shell, "path create b")
    out = run(shell, 'search "quantization"').steps[0].output
    assert len(web.requests) == requests
    assert len(blocks(out, ItemList)[0].items) == 9
    listing = run(shell, "path list").steps[0].output
    counts = {i.label.removesuffix(" (current)"): dict(i.fields)["documents"]
              for i in blocks(listing, ItemList)[0].items}
    assert counts == {"a": "9", "b": "9"}


def test_paths_only_see_their_own_papers(search_shell, web, clock):
    shell, _ = search_shell()
    web.add("https://export.arxiv.org/api/query",
            lambda req: httpx.Response(200, text=recording("arxiv_search_quantization.xml")))
    run(shell, "path create quant")
    run(shell, 'search "quantization"')
    run(shell, "path create other")
    web.routes.clear()
    web.add("https://export.arxiv.org/api/query", httpx.Response(200, text=_atom_feed()))
    web.add("https://api.semanticscholar.org/graph/v1/paper/search", httpx.Response(200, text='{"data": []}'))
    clock.advance(10)
    out = run(shell, 'search "graph neural networks"').steps[0].output
    titles = [i.label for i in blocks(out, ItemList)[0].items]
    assert titles == ["Graph Neural Networks Explained"]


def test_provider_failure_is_reported_and_the_summary_uses_what_is_stored(search_shell, web):
    shell, _ = search_shell()
    web.routes.clear()
    web.add("https://export.arxiv.org/api/query", httpx.Response(200, text=recording("arxiv_search_quantization.xml")))
    web.add("https://api.semanticscholar.org/graph/v1/paper/search",
            httpx.Response(429, text=recording("s2_search_429.json")))
    run(shell, "path create quant")
    step = run(shell, 'search "quantization"').steps[0]
    assert step.status == "ok"
    notes = [n.text for n in blocks(step.output, Note) if n.tone == "warning"]
    assert any("Semantic Scholar asked us to slow down" in n for n in notes)
    assert len(blocks(step.output, ItemList)[0].items) == 8


def test_failed_provider_is_asked_again_next_time(search_shell, web, clock):
    shell, _ = search_shell()
    web.routes.clear()
    web.add("https://export.arxiv.org/api/query", httpx.Response(200, text=recording("arxiv_search_quantization.xml")))
    web.add("https://api.semanticscholar.org/graph/v1/paper/search",
            httpx.Response(429, headers={"Retry-After": "5"}),
            httpx.Response(200, text=recording("s2_search_sample.json")))
    run(shell, "path create quant")
    run(shell, 'search "quantization"')
    clock.advance(10)
    run(shell, 'search "quantization"')
    hosts = web.hosts()
    assert hosts.count("export.arxiv.org") == 1, "arXiv's answer is reused"
    assert hosts.count("api.semanticscholar.org") == 2, "the failed provider is asked again"


def test_without_credentials_papers_are_still_collected(search_shell):
    def no_key(**kw):
        raise AIUnavailable("No Claude API credentials found. Run `ant auth login`, or set ANTHROPIC_API_KEY.")

    shell, _ = search_shell(key=False, ai=no_key)
    run(shell, "path create quant")
    step = run(shell, 'search "quantization"').steps[0]
    assert step.status == "ok"
    assert not blocks(step.output, Paragraph)
    assert any("Summary skipped" in n.text and "ant auth login" in n.text for n in blocks(step.output, Note))
    assert len(blocks(step.output, ItemList)[0].items) == 9


def test_an_answer_that_keeps_breaking_the_citation_rule_is_not_shown(search_shell):
    bad = {"summary": "Quantization is great.", "gaps": ""}
    shell, buffer = search_shell(ai=FakeClaude([bad, bad]))
    run(shell, "path create quant")
    step = run(shell, 'search "quantization"').steps[0]
    assert not blocks(step.output, Paragraph)
    assert "Quantization is great" not in buffer.getvalue()
    assert any("Summary not shown" in n.text for n in blocks(step.output, Note))


def test_search_needs_a_path_and_a_topic(search_shell, web):
    shell, buffer = search_shell()
    step = run(shell, 'search "quantization"').steps[0]
    assert step.status == "failed" and "path create" in step.message
    assert web.requests == []


def test_nothing_found_says_so_without_an_ai_call(search_shell, web, claude):
    shell, _ = search_shell()
    web.routes.clear()
    web.add("https://export.arxiv.org/api/query", httpx.Response(200, text=_atom_feed(entries=False)))
    web.add("https://api.semanticscholar.org/graph/v1/paper/search", httpx.Response(200, text='{"data": []}'))
    run(shell, "path create p")
    out = run(shell, 'search "zzzz unknown topic"').steps[0].output
    assert "Nothing in this path covers" in blocks(out, Note)[0].text
    assert claude.calls == []
    assert out.sources == []
    assert out.suggestions == ['search "zzzz unknown topic survey"']


def test_search_is_recorded_in_the_session_with_its_sources(search_shell):
    shell, _ = search_shell()
    run(shell, "path create quant")
    run(shell, 'search "quantization"')
    conn = shell.db.conn
    entry = conn.execute("SELECT * FROM session_entries WHERE kind = 'command'").fetchone()
    assert entry["typed_text"] == 'search "quantization"' and entry["status"] == "ok"
    step = conn.execute("SELECT output_json FROM entry_steps WHERE entry_id = ?", (entry["id"],)).fetchone()
    saved = json.loads(step[0])
    assert saved["command"] == "search" and len(saved["sources"]) == 9


def test_search_results_are_addressable_by_later_steps(search_shell):
    shell, _ = search_shell()
    run(shell, "path create quant")
    run(shell, 'search "quantization"')
    last = shell.state.last_output
    assert last.command == "search" and last.subject == "quantization"
    second = last.resolve(parse_address("[2]"))[0]
    assert second.label == blocks(last, ItemList)[0].items[1].label
    assert len(last.resolve(parse_address("[*]"))) == 9


def test_search_links_concepts_in_the_stored_papers(search_shell, web):
    shell, _ = search_shell()
    run(shell, "path create quant")
    out = run(shell, 'search "quantization"').steps[0].output
    activity = " ".join(n.text for n in blocks(out, Note))
    assert "concepts recognised" in activity
    conn = shell.db.conn
    assert conn.execute("SELECT COUNT(*) FROM chunks WHERE linked_at IS NULL").fetchone()[0] == 0
    linked = conn.execute("SELECT COUNT(DISTINCT concept_id) FROM mentions").fetchone()[0]
    assert linked >= 5
    assert "www.wikidata.org" not in web.hosts(), "a topic already in the dictionary is not looked up online"


def test_usage_log_records_the_ai_call_with_tokens(search_shell):
    shell, _ = search_shell()
    run(shell, "path create quant")
    run(shell, 'search "quantization"')
    rows = [dict(r) for r in shell.usage.rows()]
    ai = [r for r in rows if r["command"] == "search:ai"]
    assert len(ai) == 1 and ai[0]["model"] == "claude-haiku-5-5" and ai[0]["input_tokens"] == 1500
    assert any(r["command"] == "search" and r["status"] == "ok" for r in rows)


def _atom_feed(entries: bool = True) -> str:
    entry = """
  <entry>
    <id>http://arxiv.org/abs/2101.00099v1</id>
    <title>Graph Neural Networks Explained</title>
    <published>2021-01-01T00:00:00Z</published>
    <summary>Graph neural networks pass messages between neighbouring nodes.</summary>
    <author><name>G. Author</name></author>
  </entry>""" if entries else ""
    return f'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">{entry}</feed>'

"""Phase 9: a document's bibliography is exactly what its text cites, and every figure has a caption."""

from __future__ import annotations

import re

import httpx

from vectorscout.fetch.adapters.base import SourceDocument
from vectorscout.rendering.model import Output, Paragraph, Source

from conftest import WIKI, course_shell, run_ok, wiki_page


def _capture(monkeypatch) -> list[dict]:
    seen: list[dict] = []
    import vectorscout.documents.build as build

    real = build.build_pdf

    def capture(data, assets, out_file):
        seen.append(data)
        return real(data, assets, out_file)

    monkeypatch.setattr(build, "build_pdf", capture)
    return seen


def _runs(node):
    """Every text run in the document data, wherever it sits."""
    if isinstance(node, dict):
        if "c" in node and len(node) == 1:
            yield node
        for key, value in node.items():
            if key != "bibliography":
                yield from _runs(value)
    elif isinstance(node, list):
        for value in node:
            yield from _runs(value)


def _figures(data: dict) -> list[dict]:
    out = [data["map"]] if data["map"] else []
    for s in data["sections"]:
        out += s["figures"]
        out += [f for p in s["parts"] if p["type"] == "output" for f in p["figures"]]
    return out


def test_the_bibliography_matches_the_citations_of_a_whole_course(search_shell, web, monkeypatch):
    web.add(WIKI, wiki_page)
    seen = _capture(monkeypatch)
    shell = course_shell(search_shell, 1)
    out = run_ok(shell, "continue")
    while not out.title.startswith("Recap"):
        out = run_ok(shell, "continue")
    run_ok(shell, "teach attention")
    run_ok(shell, 'doc session "Course"')
    data = seen[-1]
    cited = {r["c"] for r in _runs(data)}
    numbers = [e["n"] for e in data["bibliography"]]
    assert numbers == list(range(1, len(numbers) + 1)), "numbered 1..n"
    assert cited == set(numbers) and cited, "every entry is cited and every citation has an entry"
    urls = [e["url"] for e in data["bibliography"]]
    assert len(urls) == len(set(urls)) and all(u.startswith("https://") for u in urls), "one entry per source"
    assert all(e["title"] for e in data["bibliography"])
    for figure in _figures(data):
        assert "".join(r.get("t", "") for r in figure["caption"]).strip(), "every figure has a caption"


def test_markers_that_name_no_source_are_dropped_and_shared_sources_get_one_number(search_shell, monkeypatch):
    seen = _capture(monkeypatch)
    shell = course_shell(search_shell, 0)
    shared = Source("S1", "Shared", "https://example.org/shared")
    first = Output(command="learn", title="one", subject="one", sources=[shared],
                   blocks=[Paragraph("Uses the shared source [S1] and a stray marker [S9].")]).finalize()
    second = Output(command="learn", title="two", subject="two",
                    sources=[Source("S1", "Own", "https://example.org/own"),
                             Source("S2", "Shared", "https://example.org/shared")],
                    blocks=[Paragraph("Its own [S1], then the shared one [S2].")]).finalize()
    shell.state.last_output = None
    from vectorscout.workflows.doc import DocWorkflow, Scope

    flow = DocWorkflow(None, None, None, shell.settings.home / "documents")
    flow.make(Scope("line"), "Shared", line_outputs=[first, second], last_output=None, path_id=None,
              path_name=None)
    data = seen[-1]
    assert [e["url"] for e in data["bibliography"]] == ["https://example.org/shared", "https://example.org/own"]
    texts = [[r for r in s["parts"][0]["blocks"][0]["runs"]] for s in data["sections"]]
    assert {"c": 1} in texts[0] and not any("S9" in r.get("t", "") for r in texts[0]), "stray marker dropped"
    assert [r["c"] for r in texts[1] if "c" in r] == [2, 1], "the shared source keeps number 1"


def test_every_image_is_captioned_with_its_source_and_a_link(search_shell, web, monkeypatch):
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (20, 20)).save(buffer, format="PNG")
    web.add("https://cdn.example.org/a.png", httpx.Response(200, content=buffer.getvalue(),
                                                           headers={"content-type": "image/png"}))
    seen = _capture(monkeypatch)
    shell = course_shell(search_shell, 0)
    shell.services.graph.knowledge.store_documents(
        [SourceDocument(kind="blog_post", title="A post", url="https://blog.example.org/a", publisher="Blog",
                        abstract="A post.", image_url="https://cdn.example.org/a.png")], None, "test", embed=False)
    shell.state.last_output = Output(
        command="learn", title="x", subject="x", blocks=[Paragraph("Text [S1].")],
        sources=[Source("S1", "A post", "https://blog.example.org/a", publisher="Blog")]).finalize()
    run_ok(shell, 'doc "Captioned"')
    [image] = [f for f in _figures(seen[-1]) if f["file"].startswith("image-")]
    caption = "".join(r.get("t", "") for r in image["caption"])
    assert re.search(r"A post.*Blog", caption) and image["link"] == "https://blog.example.org/a"
    assert {"c": 1} in image["caption"]

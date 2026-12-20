"""Phase 8: every lesson of a course cites only listed sources, and lists only what it cites."""

from __future__ import annotations

from vectorscout.rendering.citations import cited_ids

from conftest import WIKI, FakeClaude, map_answer, teach_answer, wiki_page


def test_every_lesson_cites_its_sources(search_shell, web):
    web.add(WIKI, wiki_page)
    shell, _ = search_shell(ai=FakeClaude([lambda k: teach_answer(k) or map_answer(k)] * 60))
    out = shell.handle("teach transformer").steps[-1].output
    lessons = 0
    while not out.title.startswith("Recap"):
        listed = {s.id for s in out.sources}
        assert listed and cited_ids(out) == listed, out.title
        assert all(s.url.startswith("https://") for s in out.sources)
        lessons += 1
        step = shell.handle("continue").steps[-1]
        assert step.status == "ok", step.message
        out = step.output
    assert lessons >= 3, "intro, at least one foundation, main"

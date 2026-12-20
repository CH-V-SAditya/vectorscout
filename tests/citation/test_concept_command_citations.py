"""Phase 7: every concept-command answer cites only listed sources, and the Wikipedia introduction it used."""

from __future__ import annotations

import pytest

from vectorscout.rendering.citations import cited_ids

from conftest import WIKI, FakeClaude, concept_answer, wiki_page


@pytest.mark.parametrize("line", ["isolate attention", "learn attention", "explain attention", "deep attention",
                                  "working attention", "compare attention vs transformer"])
def test_every_answer_cites_listed_sources_with_urls(search_shell, web, line):
    web.add(WIKI, wiki_page)
    shell, _ = search_shell(ai=FakeClaude([concept_answer] * 4))
    step = shell.handle(line).steps[-1]
    assert step.status == "ok", step.message
    out = step.output
    listed = {s.id for s in out.sources}
    assert listed and cited_ids(out) == listed, "every listed source is cited and every citation listed"
    assert any(s.url.startswith("https://en.wikipedia.org/wiki/") for s in out.sources), "the introduction is cited"

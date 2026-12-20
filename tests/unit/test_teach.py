"""Phase 8: `teach` and `continue` / `skip` / `stop`, through the real shell on the bundled graph (model and
Wikipedia faked)."""

from __future__ import annotations

import pytest

from vectorscout.rendering.model import Heading, Item, ItemList, Note, Output, Paragraph
from vectorscout.storage.repos import cache as cache_repo
from vectorscout.storage.repos import teach as teach_repo

from conftest import WIKI, FakeClaude, calls_for, map_answer, request_text, teach_answer, wiki_page


@pytest.fixture(autouse=True)
def wikipedia(web):
    web.add(WIKI, wiki_page)
    return web


def model(**overrides) -> FakeClaude:
    def pick(kwargs):
        system, contents = request_text(kwargs)
        for marker, reply in overrides.items():
            if marker in contents:
                return reply(kwargs) if callable(reply) else reply
        return teach_answer(kwargs) or map_answer(kwargs)

    return FakeClaude([pick] * 80)


def run(shell, line: str) -> Output:
    step = shell.handle(line).steps[-1]
    assert step.status == "ok", step.message
    return step.output


def plan_items(out: Output) -> list[Item]:
    return [b for b in out.blocks if isinstance(b, ItemList) and b.title == "Foundations, in learning order"][0].items


def notes(out: Output) -> str:
    return " ".join(b.text for b in out.blocks if isinstance(b, Note))


def lessons(ai) -> list[str]:
    """The task line of every `teach` call, in order."""
    return [request_text(c)[1].split("\n", 1)[0] for c in calls_for(ai, "teach")]


def shell_with(search_shell, ai, path: str | None = "study"):
    shell, buffer = search_shell(ai=ai)
    if path:
        run(shell, f"path create {path}")
    return shell, buffer


def concept_id(shell, name: str) -> str:
    return shell.services.graph.knowledge.resolve_concept(name).concept.id


# -- the course ---------------------------------------------------------------------------------------


def test_lesson_one_defines_the_concept_and_lists_its_foundations_in_order(search_shell):
    ai = model()
    shell, _ = shell_with(search_shell, ai)
    out = run(shell, "teach transformer")
    foundations = plan_items(out)
    total = len(foundations) + 2
    assert out.title == f"Lesson 1 of {total}: what transformer is"
    assert [b.text for b in out.blocks if isinstance(b, Heading)][:2] == ["What it is", "How it works, in one picture"]
    assert [b.text for b in out.blocks if isinstance(b, Paragraph)][0].endswith(f"1/{total}"), "progress line"
    assert foundations and all(i.concept_id for i in foundations), "drill-down: learn > [n]"
    assert out.suggestions == ["continue", "skip", "stop"] and out.sources
    assert len(calls_for(ai, "teach")) == 1, "only the lesson shown is paid for"


def test_continue_walks_the_course_in_learning_order_then_recaps(search_shell):
    ai = model()
    shell, _ = shell_with(search_shell, ai)
    first = run(shell, "teach transformer")
    names = [i.label for i in plan_items(first)]
    seen = []
    for _ in names:
        out = run(shell, "continue")
        seen.append(out.title.split(": ", 1)[1])
        assert "How it connects to transformer" in [b.text for b in out.blocks if isinstance(b, Heading)]
    assert seen == names, "foundations in the planned learning order"
    main = run(shell, "continue")
    assert main.title.endswith(": transformer") and "last lesson" in notes(main)
    parts = [b for b in main.blocks if isinstance(b, ItemList)][0].items
    assert any(dict(p.fields).get("builds on") in names for p in parts), "parts name their foundations"
    recap = run(shell, "continue")
    assert recap.title == "Recap: transformer"
    listed = [b for b in recap.blocks if isinstance(b, ItemList)][0].items
    statuses = {i.label: dict(i.fields)["status"] for i in listed}
    assert set(statuses.values()) == {"learned"} and "transformer" in statuses
    assert len(calls_for(ai, "teach")) == len(names) + 2, "one call per lesson"
    assert shell.handle("continue").steps[-1].status == "failed", "the course is finished"


def test_each_lesson_builds_on_the_ones_before_it(search_shell):
    ai = model()
    shell, _ = shell_with(search_shell, ai)
    names = [i.label for i in plan_items(run(shell, "teach transformer"))]
    if len(names) < 2:
        pytest.skip("needs two foundations")
    run(shell, "continue")
    run(shell, "continue")
    second = request_text(calls_for(ai, "teach")[-1])[1].split("\n\n", 1)[0]
    assert f'foundation "{names[1]}"' in second and f"- {names[0]}:" in second


def test_skip_leaves_out_the_next_lesson_without_a_call(search_shell):
    ai = model()
    shell, _ = shell_with(search_shell, ai)
    names = [i.label for i in plan_items(run(shell, "teach transformer"))]
    out = run(shell, "skip")
    assert out.title.startswith("Lesson 3 of") and not any(f'"{names[0]}"' in t for t in lessons(ai))
    while not out.title.startswith("Recap"):
        out = run(shell, "continue")
    recap = [b for b in out.blocks if isinstance(b, ItemList)][0].items
    assert dict(recap[0].fields)["status"] == "skipped"


def test_stop_keeps_the_place_and_teach_resumes_for_free(search_shell):
    ai = model()
    shell, _ = shell_with(search_shell, ai)
    run(shell, "teach transformer")
    lesson2 = run(shell, "continue")
    stopped = run(shell, "stop")
    assert "Paused after lesson 2" in notes(stopped)
    calls = len(ai.calls)
    again = run(shell, "teach transformer")
    assert again.title == lesson2.title and "Resuming" in notes(again) and len(ai.calls) == calls
    taught = len(calls_for(ai, "teach"))
    fresh = run(shell, "teach transformer --restart")
    assert fresh.title.startswith("Lesson 1 of") and len(calls_for(ai, "teach")) == taught, \
        "saved lessons replay for free"


def test_progress_is_kept_in_the_path(search_shell):
    shell, _ = shell_with(search_shell, model())
    names = [i.concept_id for i in plan_items(run(shell, "teach transformer"))]
    path = shell.state.path.id
    main = concept_id(shell, "transformer")
    assert cache_repo.concept_status(shell.db.conn, path, main) == "learning"
    run(shell, "continue")
    assert cache_repo.concept_status(shell.db.conn, path, main) == "learning", "lesson 1 only introduces it"
    run(shell, "continue")
    assert cache_repo.concept_status(shell.db.conn, path, names[0]) == "learned"


def test_foundations_already_learned_in_the_path_are_left_out(search_shell):
    shell, _ = shell_with(search_shell, model())
    names = [i.concept_id for i in plan_items(run(shell, "teach transformer"))]
    cache_repo.mark_concept(shell.db.conn, shell.state.path.id, names[0], "learned")
    again = plan_items(run(shell, "teach transformer --restart"))
    assert names[0] not in [i.concept_id for i in again]


def test_direct_teaches_only_direct_foundations(search_shell):
    shell, _ = shell_with(search_shell, model())
    full = plan_items(run(shell, "teach transformer"))
    short = plan_items(run(shell, "teach transformer --restart --direct"))
    graph = shell.services.graph.prerequisites(concept_id(shell, "transformer")).graph
    assert {i.concept_id for i in short} <= set(graph.prerequisites_of(graph.target.id))
    assert len(short) <= len(full) <= 6


def test_a_course_belongs_to_its_path(search_shell):
    shell, _ = shell_with(search_shell, model())
    run(shell, "teach transformer")
    run(shell, "path create other")
    assert shell.handle("continue").steps[-1].status == "failed"
    run(shell, "switch study")
    assert run(shell, "next").title.startswith("Lesson 2 of"), "`next` is `continue`"


def test_a_map_item_is_taught_from_its_own_foundations(search_shell):
    shell, _ = shell_with(search_shell, model())
    target = [b for b in run(shell, "foundation transformer").blocks if isinstance(b, ItemList)][0].items[0]
    out = run(shell, "teach > [1]")
    assert out.subject == target.label


# -- errors -------------------------------------------------------------------------------------------


def test_without_a_course_continue_skip_and_stop_say_how_to_start(search_shell):
    shell, buffer = shell_with(search_shell, model())
    for line in ("continue", "skip", "stop"):
        assert shell.handle(line).steps[-1].status == "failed"
    assert "teach <concept>" in buffer.getvalue()


def test_an_unknown_concept_cannot_be_taught(search_shell):
    ai = model()
    shell, buffer = shell_with(search_shell, ai)
    assert shell.handle('teach "zorblax widgets"').steps[-1].status == "failed"
    assert 'learn "zorblax widgets"' in buffer.getvalue() and calls_for(ai, "teach") == []


def test_a_main_lesson_naming_an_unknown_foundation_is_refused(search_shell):
    bad = {"overview": "It fits [S1].", "parts": [{"name": "P", "text": "A [S1].", "builds_on": ["quantum soup"]}] * 3}
    ai = model(**{"the final lesson": bad})
    shell, _ = shell_with(search_shell, ai, path=None)
    run(shell, "teach transformer --direct")
    while True:
        result = shell.handle("continue").steps[-1]
        if result.status == "failed":
            break
        assert not result.output.title.startswith("Recap")
    assert sum("the final lesson" in request_text(c)[1] for c in calls_for(ai, "teach")) == 2, "asked once more"
    assert teach_repo.active_run(shell.db.conn, None) is not None, "the course is kept; continue tries again"

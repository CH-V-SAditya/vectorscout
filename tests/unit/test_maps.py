"""Phase 6: `foundation`, `core` and `jargon` through the real shell, on the bundled graph (model and network faked)."""

from __future__ import annotations

import re

from vectorscout.ai.client import AIUnavailable
from vectorscout.rendering.model import Item, ItemList, Note, Output, Paragraph, output_from_dict, output_to_dict
from vectorscout.rendering.render import REVEAL_TOTAL_S, Renderer

from conftest import FakeClaude, make_console, request_text

FOUNDATIONS = {
    "transformer": [("attention", "weights tokens by relevance"),
                    ("artificial neural network", "the model family it belongs to"),
                    ("softmax function", "turns scores into attention weights")],
}
RELATED = {"transformer": [("long short-term memory", "alternative to", "the sequence model it replaced")]}


def map_answer(kwargs) -> dict:
    """Answers the graph workflow's calls: `links` from FOUNDATIONS and RELATED, nothing else proposed."""
    system, contents = request_text(kwargs)
    if "`links` writer" in system:
        items = re.findall(r"^(\d+)\. (.+?) — ", contents, flags=re.M)
        return {"concepts": [
            {"item": int(n), "known": True,
             "foundations": [{"name": name, "why": why} for name, why in FOUNDATIONS.get(label, [])],
             "related": [{"name": name, "relation": rel, "why": why} for name, rel, why in RELATED.get(label, [])]}
            for n, label in items]}
    items = [int(i) for i in re.findall(r"^(\d+)\. ", contents, flags=re.M)]
    if "`prereq` writer" in system:
        return {"verdicts": [{"item": i, "first": "neither"} for i in items]}
    return {"foundations": [], "related": []}


def model() -> FakeClaude:
    return FakeClaude([map_answer] * 40)


def no_key(**kwargs):
    raise AIUnavailable("No Claude API credentials found.")


def run(shell, line: str) -> Output:
    step = shell.handle(line).steps[-1]
    assert step.status == "ok", step.message
    return step.output


def tree(out: Output) -> list[Item]:
    return [b for b in out.blocks if isinstance(b, ItemList)][0].items


def notes(out: Output) -> str:
    return " ".join(b.text for b in out.blocks if isinstance(b, Note))


def every_item(items: list[Item]):
    for item in items:
        yield item
        yield from every_item(item.children)


# -- foundation -----------------------------------------------------------------------------------


def test_without_ai_foundation_draws_the_structural_map_numbered_in_learning_order(search_shell):
    shell, buffer = search_shell(key=False, ai=no_key)
    out = run(shell, "foundation transformer")
    items = tree(out)
    assert out.title == "Foundations of transformer" and items
    assert [i.address for i in items] == [str(n) for n in range(1, len(items) + 1)]
    order = [b.text for b in out.blocks if isinstance(b, Paragraph)][0]
    assert order.startswith("Learning order: ") and order.endswith("→ transformer")
    assert all(i.concept_id for i in every_item(items)), "every node knows its concept, for drill-down"
    assert "AI is off" in notes(out)
    assert "Sources" in buffer.getvalue() and "[1]" in buffer.getvalue()


def test_the_default_view_shows_only_confirmed_links_and_all_adds_the_suggested_ones(search_shell):
    shell, _ = search_shell(ai=model())
    out = run(shell, "foundation transformer")
    shown = {i.label for i in tree(out)}
    assert {"attention", "artificial neural network"} <= shown, "the model and the structure agree"
    assert "softmax function" not in shown, "only the model names it: suggested, not shown by default"
    assert "--all" in notes(out) and "Web search is off" in notes(out)
    full = run(shell, 'foundation "transformer" --all')
    softmax = [i for i in tree(full) if i.label == "softmax function"]
    assert softmax and "suggested, not confirmed" in dict(softmax[0].fields)["from"]
    assert "turns scores into attention weights" in dict(softmax[0].fields)["why"], "the model's reason is shown"


def test_drill_down_follows_the_concept_not_its_name(search_shell):
    shell, _ = search_shell(key=False, ai=no_key)
    first = run(shell, "foundation transformer")
    target = tree(first)[0]
    out = run(shell, "foundation > [1]")
    assert out.title == f"Foundations of {target.label}"


def test_a_built_map_is_read_without_calling_the_model_again(search_shell):
    ai = model()
    shell, _ = search_shell(ai=ai)
    for _ in range(4):  # each run proposes for prerequisites that just appeared; it settles
        run(shell, "foundation transformer")
    calls = len(ai.calls)
    run(shell, "foundation transformer")
    assert len(ai.calls) == calls


def test_progress_is_announced_before_the_model_is_asked(search_shell):
    shell, buffer = search_shell(ai=model())
    run(shell, "foundation transformer")
    assert "Asking the model for the foundations of" in buffer.getvalue()


def test_unknown_options_and_concepts_are_explained(search_shell):
    shell, buffer = search_shell(key=False, ai=no_key)
    assert shell.handle("foundation transformer --deep").steps[0].status == "failed"
    assert "Unknown option --deep" in buffer.getvalue() and "--all" in buffer.getvalue()
    assert shell.handle("foundation qwertyuiop").steps[0].status == "failed"
    assert 'search "qwertyuiop"' in buffer.getvalue()


# -- core and jargon ------------------------------------------------------------------------------


def test_core_lists_a_domains_key_concepts_with_what_they_build_on(search_shell):
    shell, _ = search_shell(key=False, ai=no_key)
    out = run(shell, 'core "machine learning"')
    items = tree(out)
    assert 1 <= len(items) <= 6 and "machine learning" not in {i.label for i in items}
    assert all(i.concept_id and i.body for i in items)
    assert out.sources and all(s.url.startswith("https://") for s in out.sources)


def test_jargon_groups_terms_without_repeats_and_numbers_them_across_groups(search_shell):
    shell, _ = search_shell(ai=model())
    out = run(shell, "jargon transformer")
    lists = [b for b in out.blocks if isinstance(b, ItemList)]
    assert lists[0].title == "Must know first"
    labels = [i.label for b in lists for i in b.items]
    assert len(labels) == len(set(labels)) and "transformer" not in labels
    addresses = [i.address for b in lists for i in b.items]
    assert addresses == [str(n) for n in range(1, len(addresses) + 1)], "`jargon > explain [*]` reaches every term"
    lstm = [i for b in lists for i in b.items if i.label == "long short-term memory"]
    assert lstm and dict(lstm[0].fields)["how"].startswith("alternative to transformer")


# -- rendering ------------------------------------------------------------------------------------


def test_the_map_reveals_itself_only_in_a_terminal_and_quickly():
    out = Output(command="foundation", title="Foundations of X", animate=True,
                 blocks=[ItemList([Item(f"concept {n}") for n in range(40)], style="tree")]).finalize()
    pauses: list[float] = []
    console, revealed = make_console(terminal=True)
    Renderer(console, sleep=pauses.append).render(out)
    assert pauses and sum(pauses) <= REVEAL_TOTAL_S + 1e-9
    assert any(line.rstrip().endswith("concept 39") for line in revealed.getvalue().splitlines()), \
        "one line per node, as without the reveal"
    pauses.clear()
    console, buffer = make_console(terminal=False)
    Renderer(console, sleep=pauses.append).render(out)
    assert not pauses and "concept 39" in buffer.getvalue()


def test_concept_ids_survive_saving_an_output():
    out = Output(command="foundation", blocks=[ItemList([Item("attention", concept_id="Q103701642")])]).finalize()
    again = output_from_dict(output_to_dict(out))
    assert next(again.items()).concept_id == "Q103701642"


def test_a_narrow_terminal_wraps_the_map_inside_its_width(search_shell):
    shell, _ = search_shell(key=False, ai=no_key)
    out = run(shell, "foundation transformer")
    console, buffer = make_console(width=40, terminal=True)
    Renderer(console, sleep=lambda _: None).render(out)
    lines = buffer.getvalue().splitlines()
    assert lines and max(len(line) for line in lines) <= 40
    assert "[1]" in buffer.getvalue()

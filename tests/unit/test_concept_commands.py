"""Phase 7: `isolate`, `learn`, `explain`, `deep`, `working`, `compare`, `ask` and plain-English translation,
through the real shell (model, network and embedder faked)."""

from __future__ import annotations

import pytest
from test_maps import map_answer

from vectorscout.ai.client import AIUnavailable
from vectorscout.rendering.model import Heading, ItemList, Note, Output, Paragraph, Steps, Table
from vectorscout.storage.repos import cache as cache_repo

from conftest import WIKI, FakeClaude, calls_for, cite, concept_answer, request_text, wiki_page


@pytest.fixture(autouse=True)
def wikipedia(web):
    web.add(WIKI, wiki_page)
    return web


def answer(kwargs) -> dict:
    system, _ = request_text(kwargs)
    found = concept_answer(kwargs)
    if found is not None:
        return found
    if "`translate` writer" in system:
        return {"possible": True, "command_line": 'learn "attention"'}
    if "`links` writer" in system or "`prereq` writer" in system or "`links_sourced` writer" in system:
        return map_answer(kwargs)
    return {"summary": cite("Quantization stores weights in fewer bits", kwargs), "gaps": ""}


def model(**overrides) -> FakeClaude:
    def pick(kwargs):
        system, _ = request_text(kwargs)
        for name, reply in overrides.items():
            if f"`{name}` writer" in system:
                return reply(kwargs) if callable(reply) else reply
        return answer(kwargs)

    return FakeClaude([pick] * 40)


def no_key(**kwargs):
    raise AIUnavailable("No Claude API credentials found.")


def run(shell, line: str) -> Output:
    step = shell.handle(line).steps[-1]
    assert step.status == "ok", step.message
    return step.output


def notes(out: Output) -> str:
    return " ".join(b.text for b in out.blocks if isinstance(b, Note))


# -- the five single-concept commands ------------------------------------------------------------


def test_learn_has_four_cited_sections_from_the_wikipedia_introduction(search_shell, web):
    ai = model()
    shell, buffer = search_shell(ai=ai)
    out = run(shell, "learn attention")
    assert [b.text for b in out.blocks if isinstance(b, Heading)] == [
        "What it is", "How it works", "Example", "Where it is used"]
    assert [s.url for s in out.sources] == ["https://en.wikipedia.org/wiki/Attention_(machine_learning)"]
    assert len(calls_for(ai, "learn")) == 1
    assert "Sources" in buffer.getvalue()


@pytest.mark.parametrize(("command", "shape"), [
    ("isolate", lambda out: sum(isinstance(b, Paragraph) for b in out.blocks) == 2),
    ("explain", lambda out: out.blocks[1].text.startswith("Think of it like this:")),
    ("deep", lambda out: [b.text for b in out.blocks if isinstance(b, Heading)] == ["Simple", "Intermediate",
                                                                                   "Advanced"]),
    ("working", lambda out: len([b for b in out.blocks if isinstance(b, Steps)][0].steps) == 6),
])
def test_each_command_lays_out_its_own_shape(search_shell, command, shape):
    shell, _ = search_shell(ai=model())
    out = run(shell, f"{command} attention")
    assert shape(out) and out.sources and out.title.startswith(command.capitalize())


def test_a_saved_answer_is_shown_again_without_a_call(search_shell, web):
    ai = model()
    shell, _ = search_shell(ai=ai)
    run(shell, "learn attention")
    wiki_requests = [r for r in web.requests if r.url.host == "en.wikipedia.org"]
    again = run(shell, 'learn "attention"')
    assert len(calls_for(ai, "learn")) == 1 and "Saved answer" in notes(again)
    assert [r for r in web.requests if r.url.host == "en.wikipedia.org"] == wiki_requests, "the intro is kept"
    run(shell, "learn attention --refresh")
    assert len(calls_for(ai, "learn")) == 2


def test_new_evidence_refreshes_a_saved_answer(search_shell):
    ai = model()
    shell, _ = search_shell(ai=ai)
    run(shell, "explain attention")
    concept = shell.services.graph.knowledge.resolve_concept("attention").concept
    cache_repo.save_intro(shell.db.conn, cache_repo.Intro(concept.id, concept.wikipedia_url, "Attention",
                                                          "Attention, rewritten with new facts."))
    out = run(shell, "explain attention")
    assert len(calls_for(ai, "explain")) == 2 and "Saved answer" not in notes(out)


def test_no_evidence_means_no_call_and_a_way_forward(search_shell):
    ai = model()
    shell, _ = search_shell(ai=ai)
    out = run(shell, 'learn "zorblax widgets"')
    assert ai.calls == [] and "never from the model's memory" in notes(out)
    assert out.suggestions == ['search "zorblax widgets"']


def test_a_reply_that_fails_its_checks_is_asked_once_more_then_explained(search_shell):
    bad = {"steps": ["One [S1].", "Two [S1]."]}
    ai = model(working=bad)
    shell, buffer = search_shell(ai=ai)
    step = shell.handle("working attention").steps[-1]
    assert step.status == "failed" and len(calls_for(ai, "working")) == 2
    assert "nothing was shown" in buffer.getvalue()


def test_an_invented_source_is_never_shown(search_shell):
    ai = model(explain=lambda k: {"explanation": "It picks what matters [S9].", "analogy": "Like [S9]."})
    shell, _ = search_shell(ai=ai)
    assert shell.handle("explain attention").steps[-1].status == "failed"


def test_without_a_key_the_command_says_what_it_needs(search_shell):
    shell, buffer = search_shell(key=False, ai=no_key)
    assert shell.handle("learn attention").steps[-1].status == "failed"
    assert "needs an AI key" in buffer.getvalue()


def test_studying_a_concept_marks_it_learning_in_the_active_path(search_shell):
    shell, _ = search_shell(ai=model())
    run(shell, "path create study")
    run(shell, "isolate attention")
    concept = shell.services.graph.knowledge.resolve_concept("attention").concept
    assert cache_repo.concept_status(shell.db.conn, shell.state.path.id, concept.id) == "learning"


def test_a_map_item_is_learned_by_its_concept(search_shell):
    shell, _ = search_shell(ai=model())
    first = run(shell, "foundation transformer")
    target = [b for b in first.blocks if isinstance(b, ItemList)][0].items[0]
    out = run(shell, "learn > [1]")
    assert out.subject == target.label


def test_unknown_options_are_refused(search_shell):
    shell, buffer = search_shell(ai=model())
    assert shell.handle("learn attention --deep").steps[0].status == "failed"
    assert "--refresh" in buffer.getvalue()


# -- compare and ask -----------------------------------------------------------------------------


def test_compare_puts_both_sides_in_a_table(search_shell):
    ai = model()
    shell, _ = search_shell(ai=ai)
    out = run(shell, "compare attention vs transformer")
    table = [b for b in out.blocks if isinstance(b, Table)][0]
    assert table.columns[1:] == [out.subject.split(" vs ")[0], out.subject.split(" vs ")[1]]
    assert len(table.rows) == 3 and len(out.sources) >= 1
    run(shell, "compare attention vs transformer")
    assert len(calls_for(ai, "compare")) == 1, "saved"


def test_ask_needs_a_path_and_answers_only_from_it(search_shell):
    ai = model()
    shell, buffer = search_shell(ai=ai)
    assert shell.handle('ask "what is quantization?"').steps[-1].status == "failed"
    assert "path create" in buffer.getvalue()
    run(shell, "path create q")
    empty = run(shell, 'ask "what is quantization?"')
    assert calls_for(ai, "ask") == [] and empty.suggestions == ['search "what is quantization?"']
    run(shell, "search quantization")
    out = run(shell, 'ask "what is quantization?"')
    assert len(calls_for(ai, "ask")) == 1 and out.sources
    assert all(s.url.startswith("http") for s in out.sources)


# -- plain English -------------------------------------------------------------------------------


def test_an_unmatched_request_is_translated_once_proposed_and_remembered(search_shell):
    ai = model()
    shell, buffer = search_shell(ai=ai)
    shell.handle("could you walk me through attention please")
    assert len(calls_for(ai, "translate")) == 1
    assert 'learn "attention"' in buffer.getvalue(), "proposed, not run (scripted UI)"
    assert calls_for(ai, "learn") == []
    shell.handle("Could you walk me  through attention please?")
    assert len(calls_for(ai, "translate")) == 1, "the same request (case, spacing, punctuation aside) is free"


def test_a_translation_that_is_not_a_valid_command_is_never_proposed(search_shell):
    ai = model(translate={"possible": True, "command_line": "frobnicate everything"})
    shell, buffer = search_shell(ai=ai)
    shell.handle("please frobnicate everything for me")
    assert "→ frobnicate" not in buffer.getvalue() and "couldn't match" in buffer.getvalue()
    assert cache_repo.translation(shell.db.conn, "please frobnicate everything for me") is None


def test_an_accepted_translation_runs_and_is_counted(search_shell):
    ai = model()
    shell, _ = search_shell(ai=ai)
    shell.ui.propose = lambda line: line
    result = shell.handle("could you walk me through attention please")
    assert result.steps[-1].status == "ok" and len(calls_for(ai, "learn")) == 1
    row = cache_repo.translation(shell.db.conn, "could you walk me through attention please")
    assert row == ('learn "attention"', "ai", 1)


def test_two_word_typos_are_not_sent_to_the_model(search_shell):
    ai = model()
    shell, buffer = search_shell(ai=ai)
    shell.handle("lern attention")
    assert ai.calls == [] and "Unknown command" in buffer.getvalue()



def test_a_chain_refines_the_same_concept(search_shell):
    ai = model()
    shell, _ = search_shell(ai=ai)
    result = shell.handle("learn attention > working")
    assert [s.status for s in result.steps] == ["ok", "ok"]
    assert result.steps[1].output.subject == result.steps[0].output.subject
    assert len(calls_for(ai, "working")) == 1


def test_a_range_of_map_items_runs_once_per_concept(search_shell):
    ai = model()
    shell, _ = search_shell(ai=ai)
    run(shell, "foundation transformer")
    result = shell.handle("isolate > [1-2]")
    assert [s.status for s in result.steps] == ["ok"], "one combined output"
    asked = [request_text(c)[1] for c in calls_for(ai, "isolate")]
    assert len(asked) == 2 and asked[0] != asked[1], "one call per concept"

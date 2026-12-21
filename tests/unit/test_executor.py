"""Executor behaviour through the shell, using fake handlers (see conftest)."""


def statuses(result):
    return [(s.command, s.status) for s in result.steps]


def test_refine_passes_reference_to_next_step(shell_factory, calls):
    shell, _, _ = shell_factory()
    shell.handle('foundation "RAG" > learn > [2]')
    assert calls.log == [("foundation", "RAG"), ("learn", "Embeddings")]


def test_refine_without_reference_uses_previous_subject(shell_factory, calls):
    shell, _, _ = shell_factory()
    shell.handle('isolate "embeddings" > explain')
    assert calls.log == [("isolate", "embeddings"), ("explain", "embeddings")]


def test_and_stops_after_failure(shell_factory, calls):
    shell, out, _ = shell_factory()
    result = shell.handle('search "q" && foundation "q"')
    assert statuses(result) == [("search", "failed"), ("foundation", "skipped")]
    assert ("foundation", "q") not in calls.log
    assert "no network" in out.getvalue()


def test_then_runs_after_failure(shell_factory, calls):
    shell, _, _ = shell_factory()
    result = shell.handle('search "q" ; foundation "q"')
    assert statuses(result) == [("search", "failed"), ("foundation", "ok")]
    assert result.status == "partial"


def test_failed_and_skips_the_whole_rest_of_the_and_chain(shell_factory):
    shell, _, _ = shell_factory()
    result = shell.handle('search "q" && learn "a" && learn "b" ; learn "c"')
    assert statuses(result) == [("search", "failed"), ("learn", "skipped"), ("learn", "skipped"), ("learn", "ok")]


def test_reference_targets_session_last_output_for_first_step(shell_factory, calls):
    shell, _, _ = shell_factory()
    shell.handle('foundation "RAG"')
    shell.handle("deep > [1.2]")
    assert calls.log[-1] == ("deep", "Training data")


def test_chain_references_resolve_against_previous_step(shell_factory, calls):
    shell, _, _ = shell_factory()
    shell.handle('foundation "RAG"')
    shell.handle("deep > [2] > isolate > [2]")
    assert calls.log[-2:] == [("deep", "Embeddings"), ("isolate", "Embeddings part B")]


def test_invalid_reference_stops_the_line(shell_factory, calls):
    shell, out, _ = shell_factory()
    shell.handle('foundation "RAG"')
    result = shell.handle('learn > [9] ; learn "other"')
    assert "Invalid reference" in out.getvalue()
    assert result.stopped == "Invalid reference"
    assert ("learn", "other") not in calls.log


def test_reference_without_any_previous_output(shell_factory):
    shell, out, _ = shell_factory()
    result = shell.handle("learn > [1]")
    assert "Invalid reference" in out.getvalue()
    assert result.status == "failed"


def test_failsafe_runs_only_first_command(shell_factory, calls):
    shell, out, _ = shell_factory()
    result = shell.handle('learn "RAG" && blorp "x" && deep "y"')
    assert calls.log == [("learn", "RAG")]
    assert "Only the first command ran" in out.getvalue()
    assert result.problems


def test_failsafe_runs_nothing_when_first_is_invalid(shell_factory, calls):
    shell, _, _ = shell_factory()
    shell.handle('compare "a" && learn "b"')
    assert calls.log == []


def test_missing_subject_is_an_error(shell_factory, calls):
    shell, out, _ = shell_factory()
    shell.handle("learn")
    assert calls.log == []
    assert "needs a concept" in out.getvalue()


def test_fan_out_runs_once_per_item_and_combines(shell_factory, calls):
    shell, _, _ = shell_factory()
    shell.handle('foundation "RAG" > learn [*]')
    assert [c for c in calls.log if c[0] == "learn"] == [
        ("learn", "Language models"), ("learn", "Embeddings"), ("learn", "Information retrieval")]
    assert shell.state.last_output.command == "learn"


def test_cost_guard_asks_above_five_items_and_can_cancel(shell_factory, calls):
    shell, _, ui = shell_factory(confirm=[False])
    result = shell.handle('jargon "RAG" > explain [*]')
    assert ui.questions and "7 items" in ui.questions[0]
    assert not [c for c in calls.log if c[0] == "explain"]
    assert statuses(result)[-1] == ("explain", "skipped")


def test_cost_guard_continue(shell_factory, calls):
    shell, _, _ = shell_factory(confirm=[True])
    shell.handle('jargon "RAG" > explain [*]')
    assert len([c for c in calls.log if c[0] == "explain"]) == 7


def test_not_built_yet_message(shell_factory):
    shell, out, _ = shell_factory(planned=True)
    result = shell.handle("roadmap status")
    assert "planned for Phase 12" in out.getvalue()
    assert result.status == "failed"


def test_suggestions_only_show_valid_built_commands(shell_factory):
    shell, out, _ = shell_factory()
    shell.handle('foundation "RAG"')
    assert 'Next: learn "RAG"  ·  learn > [2]' in out.getvalue()


def test_exit_stops_the_shell(shell_factory):
    import pytest

    from vectorscout.commands.context import ExitShell

    shell, _, _ = shell_factory()
    with pytest.raises(ExitShell):
        shell.handle('learn "x" ; exit')

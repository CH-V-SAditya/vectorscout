"""Phase 1: paths, sessions, recording, notes, pins and recall (PLAN.md §9, Phase 1 tests)."""

from __future__ import annotations

import datetime as dt
import json

import pytest

from vectorscout.shell.app import Shell
from vectorscout.shell.ui import ScriptedUI

from conftest import make_console

TODAY = dt.date(2026, 12, 20)


@pytest.fixture
def sh(shell_factory):
    """A shell with fake AI commands; returns (shell, run) where run() gives the printed text."""
    shell, buffer, ui = shell_factory()
    shell.workspace._today = TODAY

    def run(line: str, *, choose: str | None = None, confirm: bool | None = None) -> str:
        if choose is not None:
            ui.choices.append(choose)
        if confirm is not None:
            ui.confirm_answers.append(confirm)
        start = len(buffer.getvalue())
        shell.handle(line)
        return buffer.getvalue()[start:]

    return shell, run


def q(shell: Shell, sql: str, *params) -> list:
    return [tuple(r) for r in shell.db.conn.execute(sql, params)]


# -- paths -----------------------------------------------------------------------


def test_path_create_switches_and_rejects_duplicates(sh):
    shell, run = sh
    assert "Created path quantization and switched to it." in run("path create quantization")
    assert shell.state.path and shell.state.path.name == "quantization"
    assert "already exists" in run("path create Quantization")
    assert len(q(shell, "SELECT id FROM paths")) == 1


@pytest.mark.parametrize("bad", ['path create', 'path create "#x"', 'path create "a [S1]"', "path create " + "x" * 65])
def test_bad_path_names_are_refused(sh, bad):
    shell, run = sh
    run(bad)
    assert q(shell, "SELECT COUNT(*) FROM paths") == [(0,)]


def test_switch_by_name_reference_and_picker(sh):
    shell, run = sh
    run("path create rag")
    run("path create agents")
    assert "Switch successful: switched to rag path" in run("switch RAG")
    text = run("path list")
    assert "[1] agents" in text and "[2] rag (current)" in text
    assert "switched to agents path" in run("switch > [1]")
    assert "switched to rag path" in run("switch", choose="2")
    assert "No path chosen" in run("switch")  # picker cancelled
    assert shell.state.path.name == "rag"


def test_missing_path_is_reported(sh):
    shell, run = sh
    assert "No path named 'nope'" in run("switch nope")
    assert shell.state.path is None


def test_active_path_and_session_survive_restart(settings, sh):
    shell, run = sh
    run("path create rag")
    run("session new week-1")
    shell.db.close()
    console, _ = make_console()
    again = Shell(settings, console, ui=ScriptedUI(), plain=True)
    again.start()
    assert again.prompt_text() == "vectorscout [rag / week-1]> "
    again.db.close()


# -- recording -------------------------------------------------------------------


def test_every_line_and_chain_step_is_recorded_in_order(sh):
    shell, run = sh
    run("path create rag")
    run('foundation "RAG" > learn > [2]')
    run('learn "x" ; explain "y"')
    entries = q(shell, "SELECT seq, typed_text, status FROM session_entries ORDER BY seq")
    assert entries == [(1, 'foundation "RAG" > learn > [2]', "ok"), (2, 'learn "x" ; explain "y"', "ok")]
    steps = q(shell, "SELECT e.seq, s.step_index, s.group_index, s.command, s.target, s.status "
                     "FROM entry_steps s JOIN session_entries e ON e.id = s.entry_id ORDER BY e.seq, s.step_index")
    assert steps == [(1, 0, 0, "foundation", None, "ok"), (1, 1, 0, "learn", "[2]", "ok"),
                     (2, 0, 0, "learn", None, "ok"), (2, 1, 1, "explain", None, "ok")]
    output = json.loads(q(shell, "SELECT output_json FROM entry_steps WHERE command = 'foundation'")[0][0])
    assert output["sources"][0]["url"] == "https://arxiv.org/abs/2005.11401"


def test_first_recorded_line_creates_a_date_session_linked_to_the_path(sh):
    shell, run = sh
    run("path create rag")
    run("help")  # housekeeping is not recorded and creates no session
    assert shell.state.session is None
    run('learn "RAG"')
    assert shell.state.session.name == "2026-12-20"
    assert q(shell, "SELECT p.name, sp.link_kind FROM session_paths sp JOIN paths p ON p.id = sp.path_id") == [
        ("rag", "auto")]


def test_session_new_does_not_land_in_an_automatic_session(sh):
    shell, run = sh
    run("session new week-1")
    assert q(shell, "SELECT name FROM sessions") == [("week-1",)]
    assert q(shell, "SELECT COUNT(*) FROM session_entries") == [(0,)]


def test_failed_and_partial_lines_are_marked(sh):
    shell, run = sh
    run('search "q"')  # handler fails
    run('learn "a" && search "b" && learn "c"')
    run('learn "a" > nonsense')  # failsafe: only the first ran
    run('learn "unclosed')  # parse error
    rows = q(shell, "SELECT seq, status FROM session_entries ORDER BY seq")
    assert rows == [(1, "failed"), (2, "partial"), (3, "partial"), (4, "failed")]
    statuses = q(shell, "SELECT s.command, s.status FROM entry_steps s JOIN session_entries e "
                        "ON e.id = s.entry_id WHERE e.seq = 2 ORDER BY s.step_index")
    assert statuses == [("learn", "ok"), ("search", "failed"), ("learn", "skipped")]


def test_withheld_output_is_recorded_without_its_content(sh):
    shell, run = sh
    run('ask "x"')
    assert q(shell, "SELECT status, output_json FROM entry_steps") == [("withheld", None)]


def test_plain_english_keeps_typed_and_run_lines(shell_factory):
    shell, _, _ = shell_factory(run_proposals=True)
    shell.handle("teach me transformers")
    assert q(shell, "SELECT typed_text, line_text FROM session_entries") == [
        ("teach me transformers", 'teach "transformers"')]


def test_session_switching_paths_records_each_path_and_links_both(sh):
    shell, run = sh
    run("path create rag")
    run("session new study")
    run('learn "a"')
    run("path create agents")
    run('learn "b"')
    rows = q(shell, "SELECT e.seq, p.name FROM session_entries e JOIN paths p ON p.id = e.path_id ORDER BY e.seq")
    assert rows == [(1, "rag"), (2, "agents")]
    step_paths = q(shell, "SELECT p.name FROM entry_steps s JOIN paths p ON p.id = s.path_id ORDER BY s.id")
    assert step_paths == [("rag",), ("agents",)]
    linked = q(shell, "SELECT p.name FROM session_paths sp JOIN paths p ON p.id = sp.path_id ORDER BY p.name")
    assert linked == [("agents",), ("rag",)]


def test_usage_log_carries_the_session(sh):
    shell, run = sh
    run("session new s")
    run('learn "a"')
    assert q(shell, "SELECT command, session_id FROM usage_log WHERE command = 'learn'") == [
        ("learn", shell.state.session.id)]


# -- sessions --------------------------------------------------------------------


def test_reopening_a_session_restores_its_references(sh):
    shell, run = sh
    run("session new one")
    run('foundation "RAG"')
    run("session new two")
    run('learn "other"')
    assert shell.state.last_output.command == "learn"
    text = run("session open one")
    assert "#1" in text and 'foundation "RAG"' in text
    assert shell.state.last_output.command == "foundation"
    run("learn > [2]")
    assert q(shell, "SELECT typed_text FROM session_entries e JOIN sessions s ON s.id = e.session_id "
                    "WHERE s.name = 'one' ORDER BY seq") == [('foundation "RAG"',), ("learn > [2]",)]
    assert shell.state.last_output.subject == "Embeddings"


def test_session_show_lists_entries_notes_and_pins(sh):
    shell, run = sh
    run("session new s")
    run('learn "RAG"')
    run('note "retrieval quality matters [S1]"')
    run("pin #1")
    text = run("session show")
    assert "[1] #1  learn \"RAG\": learn: RAG" in text
    assert "#2  note: retrieval quality matters (S1)" in text  # never mistaken for a citation
    assert "pinned: yes" in text


def test_session_list_scoped_to_path_and_all(sh):
    shell, run = sh
    run("path create rag")
    run("session new a")
    run("path create agents")
    run("session new b")
    text = run("session list")
    assert "Sessions linked to agents" in text and "[1] b (current)" in text and "[2]" not in text
    everything = run("session list all")
    assert "[1] b (current)" in everything and "[2] a" in everything


def test_session_rename_and_delete(sh):
    shell, run = sh
    run("session new old")
    run('learn "a"')
    assert "Renamed session old to new." in run("session rename new")
    assert shell.prompt_text().endswith("[new]> ")
    assert "Kept the session." in run("session delete new", confirm=False)
    assert "Deleted session new." in run("session delete new", confirm=True)
    assert shell.state.session is None and shell.state.last_output is None
    assert q(shell, "SELECT COUNT(*) FROM session_entries") == [(0,)]
    assert q(shell, "SELECT COUNT(*) FROM entry_steps") == [(0,)]


def test_manual_link_and_unlink(sh):
    shell, run = sh
    run("path create rag")
    run("path create agents")
    run("session new s")  # auto-linked to agents
    assert "Linked session s to path rag." in run("session link s rag")
    run("switch rag")
    run('learn "a"')  # recording in rag tries an auto link, which never downgrades the manual one
    assert q(shell, "SELECT p.name, link_kind FROM session_paths sp JOIN paths p ON p.id = sp.path_id "
                    "ORDER BY p.name") == [("agents", "auto"), ("rag", "manual")]
    assert "Unlinked" in run("session unlink s agents")
    assert "is not linked" in run("session unlink s agents")


def test_pin_last_and_ranges(sh):
    shell, run = sh
    assert "No session yet" in run("pin")
    run("session new s")
    assert "Nothing to pin yet" in run("pin")
    for word in "abcd":
        run(f'learn "{word}"')
    assert "Pinned #4." in run("pin")
    assert "Pinned #1–#2." in run("pin #1-#2")
    assert "entries #1–#4" in run("pin #3-#9")
    assert "not a session entry" in run("pin 3")
    assert q(shell, "SELECT seq FROM session_entries WHERE pinned = 1 ORDER BY seq") == [(1,), (2,), (4,)]


# -- merges ----------------------------------------------------------------------


def test_session_merge_keeps_time_order_notes_and_links_then_restores_exactly(sh):
    shell, run = sh
    run("path create rag")
    run("session new a")
    run('learn "a1"')
    run('note "note in a"')
    run("path create agents")
    run("session new b")
    run('learn "b1"')
    run("pin")
    run("session open a")
    run('learn "a2"')
    before = q(shell, "SELECT id, name, status, archived_at, merged_into FROM sessions ORDER BY id")

    assert "Merged a and b into course" in run("session merge a b as course")
    assert shell.state.session.name == "course"
    rows = q(shell, "SELECT e.seq, e.kind, e.typed_text, e.original_ref, e.pinned FROM session_entries e "
                    "JOIN sessions s ON s.id = e.session_id WHERE s.name = 'course' ORDER BY e.seq")
    assert rows == [(1, "command", 'learn "a1"', "a#1", 0), (2, "note", "note in a", "a#2", 0),
                    (3, "command", 'learn "b1"', "b#1", 1), (4, "command", 'learn "a2"', "a#3", 0)]
    assert q(shell, "SELECT COUNT(*) FROM entry_steps s JOIN session_entries e ON e.id = s.entry_id "
                    "JOIN sessions x ON x.id = e.session_id WHERE x.name = 'course'") == [(3,)]
    linked = q(shell, "SELECT p.name FROM session_paths sp JOIN paths p ON p.id = sp.path_id "
                      "JOIN sessions s ON s.id = sp.session_id WHERE s.name = 'course' ORDER BY p.name")
    assert linked == [("agents",), ("rag",)]
    assert "archived" in run("session list all")
    assert "is archived" in run("session open a")

    assert "Restored a and b; course is archived." in run("session restore course")
    after = q(shell, "SELECT id, name, status, archived_at, merged_into FROM sessions WHERE name <> 'course' "
                     "ORDER BY id")
    assert after == before
    assert shell.state.session.name == "a"


def test_path_merge_keeps_every_session_link_and_restores_exactly(sh):
    shell, run = sh
    run("path create lora")
    run("session new s1")
    run("path create qlora")
    run("session new s2")
    run("session link s1 qlora")
    before = q(shell, "SELECT id, name, status, archived_at, merged_into FROM paths ORDER BY id")

    assert "Merged lora and qlora into finetuning" in run("path merge lora qlora as finetuning")
    assert shell.state.path.name == "finetuning"
    links = q(shell, "SELECT s.name, sp.link_kind FROM session_paths sp JOIN sessions s ON s.id = sp.session_id "
                     "JOIN paths p ON p.id = sp.path_id WHERE p.name = 'finetuning' ORDER BY s.name")
    assert links == [("s1", "manual"), ("s2", "auto")]
    text = run("path list")
    assert "finetuning (current)" in text and "lora" not in text.replace("finetuning", "")
    assert "lora (archived)" in run("path list all")
    assert "is archived" in run("switch lora")

    assert "Restored lora and qlora; finetuning is archived." in run("path restore finetuning")
    after = q(shell, "SELECT id, name, status, archived_at, merged_into FROM paths WHERE name <> 'finetuning' "
                     "ORDER BY id")
    assert after == before
    assert shell.state.path.name == "lora"


def test_merge_into_an_original_name_and_errors(sh):
    shell, run = sh
    run("path create a")
    run("path create b")
    assert "Usage: path merge" in run("path merge a b c")
    assert "two different" in run("path merge a a as c")
    assert "Merged a and b into a" in run("path merge a b as a")
    run("path create c")
    assert "nothing to restore" in run("path restore c")


def test_deleting_a_merged_session_gives_back_its_originals(sh):
    shell, run = sh
    run("session new a")
    run('learn "x"')
    run("session new b")
    run("session merge a b as ab")
    text = run("session delete ab", confirm=True)
    assert "Deleted session ab." in text
    assert any("originals (a, b) will be restored" in question for question in shell.ui.questions)
    assert q(shell, "SELECT name, status FROM sessions ORDER BY id") == [("a", "active"), ("b", "active")]


# -- recall ----------------------------------------------------------------------


def test_recall_finds_entries_across_sessions_scoped_to_the_path(sh):
    shell, run = sh
    run("path create rag")
    run("session new one")
    run('learn "attention"')
    run("session new two")
    run('note "attention is all you need"')
    run('learn "tokens"')
    run("path create other")
    run("session new three")
    run('explain "attention heads"')
    run("switch rag")

    text = run('recall "attention"')
    assert 'one #1  learn "attention"' in text and "two #1  note: attention is all you need" in text
    assert "attention heads" not in text and "Searched sessions linked to rag" in text
    everywhere = run('recall all "attention"')
    assert "three #1" in everywhere and "Searched all sessions" in everywhere
    assert "Nothing in sessions linked to rag mentions zebra" in run('recall "zebra"')


def test_recall_matches_output_text_and_ignores_failures(sh):
    shell, run = sh
    run("session new s")
    run('foundation "RAG"')  # output mentions "Embeddings"
    run('search "embeddings"')  # failed: not recalled
    text = run('recall "embeddings"')
    assert 's #1  foundation "RAG"' in text and "#2" not in text


def test_recall_treats_like_wildcards_literally(sh):
    shell, run = sh
    run("session new s")
    run('learn "a"')
    assert "Nothing in all sessions mentions %" in run('recall "%"')


def test_recall_expands_a_concept_to_its_other_names_as_whole_words(sh):
    shell, run = sh
    run("session new s")
    run('note "retrieval-augmented generation grounds answers in sources"')
    run('note "the average of the drag coefficients"')  # "rag" only inside other words
    text = run('recall "RAG"')
    assert "s #1  note: retrieval-augmented generation" in text
    assert "#2" not in text


def test_confirmations_do_not_replace_the_reference_target(sh):
    shell, run = sh
    run("session new s")
    run('foundation "RAG"')
    run('note "remember this"')
    run("pin")
    assert shell.state.last_output.command == "foundation"
    run("learn > [2]")
    assert shell.state.last_output.subject == "Embeddings"


def test_switching_paths_alone_does_not_link_the_session(sh):
    shell, run = sh
    run("path create rag")
    run("session new s")
    run("path create agents")
    run("switch rag")
    assert q(shell, "SELECT p.name FROM session_paths sp JOIN paths p ON p.id = sp.path_id") == [("rag",)]


def test_saved_outputs_round_trip_with_sources_and_numbering():
    from vectorscout.rendering.model import output_from_dict, output_to_dict

    from conftest import sample_output

    original = sample_output().finalize()
    restored = output_from_dict(json.loads(json.dumps(output_to_dict(original))))
    assert restored.addresses == original.addresses
    assert [s.url for s in restored.sources] == [s.url for s in original.sources]
    assert list(restored.texts()) == list(original.texts())


def test_times_are_shown_in_local_time():
    from vectorscout.commands.workspace import _when

    utc = dt.datetime(2026, 12, 19, 19, 19, tzinfo=dt.UTC)
    assert _when("2026-12-19T19:19:00.000Z") == utc.astimezone().strftime("%Y-%m-%d %H:%M")

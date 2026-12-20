"""Phase 9: `doc`, through the real shell (model, Wikipedia and the web faked) and on its own parts."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from vectorscout.commands.context import CommandError
from vectorscout.commands.doc import parse
from vectorscout.documents.build import build_pdf, file_name, template_text
from vectorscout.documents.model import LAYOUTS, Document, NotePart, Part, Section, to_data
from vectorscout.rendering.model import Heading, Item, ItemList, Note, Output, Paragraph, Source, Steps, Table
from vectorscout.storage.repos import docs as docs_repo
from vectorscout.syntax import tokenize
from vectorscout.workflows.doc import DocWorkflow, NotePiece, Piece, Scope

from conftest import WIKI, course_shell, run_ok, sample_output, wiki_page


@pytest.fixture(autouse=True)
def wikipedia(web):
    web.add(WIKI, wiki_page)
    return web


@pytest.fixture
def built(monkeypatch):
    """Every document's data, as the template received it."""
    seen: list[dict] = []
    import vectorscout.documents.build as build

    real = build.build_pdf

    def capture(data, assets, out_file):
        seen.append(data)
        return real(data, assets, out_file)

    monkeypatch.setattr(build, "build_pdf", capture)
    return seen


def saved(shell, line: str) -> tuple[Output, Path]:
    step = shell.handle(line).steps[-1]
    assert step.status == "ok", step.message
    path = Path(step.output.blocks[0].text)
    assert path.is_file() and path.read_bytes().startswith(b"%PDF")
    return step.output, path


def failure(shell, line: str) -> str:
    step = shell.handle(line).steps[-1]
    assert step.status == "failed"
    return step.message or ""


def pages(out: Output) -> int:
    return int(re.match(r"(\d+) page", out.blocks[1].text).group(1))


def titles(data: dict) -> list[str]:
    return [s["title"] for s in data["sections"]]


def output_parts(data: dict) -> list[dict]:
    return [p for s in data["sections"] for p in s["parts"] if p["type"] == "output"]


def text_of(runs: list[dict]) -> str:
    return "".join(r.get("t", "") for r in runs)


def args(line: str):
    return tokenize(line)[1:]


def course(search_shell, lessons: int = 2):
    return course_shell(search_shell, lessons)


def shell_with(search_shell, path: str | None = "study"):
    return course_shell(search_shell, 0, path)


# -- the forms of `doc` ------------------------------------------------------------------------------


def test_scope_and_title_are_read_from_every_form():
    cases = {
        'doc "T"': ("line", "outputs", None, "T"),
        'doc #3-#7 "T"': ("entries", "outputs", None, "T"),
        "doc pinned": ("pinned", "outputs", None, None),
        'doc session "T"': ("session", "study_notes", None, "T"),
        'doc session journal "Week 1"': ("session", "journal", None, "Week 1"),
        'doc session 2026-12-19 journal "T"': ("session", "journal", "2026-12-19", "T"),
        'doc session "Old notes" "T"': ("session", "study_notes", "Old notes", "T"),
        'doc path "T"': ("path", "study_notes", None, "T"),
    }
    for line, (kind, fmt, name, title) in cases.items():
        scope, got = parse(args(line))
        assert (scope.kind, scope.format, scope.session_name, got) == (kind, fmt, name, title), line
    scope, _ = parse(args("doc #4"))
    assert (scope.start, scope.end) == (4, 4)
    for bad in ("doc RAG notes", 'doc pinned extra "T"', "doc #0", "doc #x", 'doc "a" "b"'):
        with pytest.raises(CommandError):
            parse(args(bad))


def test_line_outputs_become_one_document(search_shell, built):
    shell = shell_with(search_shell)
    out, path = saved(shell, 'teach transformer > doc "Lesson one"')
    assert path.name == "Lesson one.pdf" and path.parent.name == "documents"
    data = built[-1]
    assert data["title"] == "Lesson one" and len(output_parts(data)) == 1
    assert output_parts(data)[0]["layout"] == "lesson", "teach outputs use the lesson layout"
    assert out.title == "Saved: Lesson one" and pages(out) >= 1
    assert out.sets_context is False, "the confirmation is not something to drill into"


def test_without_a_scope_doc_takes_the_last_output_and_names_the_file_after_it(search_shell, built):
    shell = course(search_shell, 2)
    _, path = saved(shell, "doc")
    assert path.stem == file_name(built[-1]["title"]) and built[-1]["title"].startswith("Lesson 2 of")
    assert len(output_parts(built[-1])) == 1


def test_doc_needs_something_to_put_in(search_shell):
    shell = shell_with(search_shell)
    assert "Nothing to put in a document yet" in failure(shell, 'doc "Empty"')
    assert "Nothing is pinned" in failure(shell, 'doc pinned "P"')


def test_entry_ranges_leave_failed_lines_out(search_shell, built):
    shell = course(search_shell, 1)  # #1 teach
    assert shell.handle("doc #99").steps[-1].status == "failed"  # #2: a failed line
    run_ok(shell, "continue")  # #3
    saved(shell, 'doc #1-#3 "Two lessons"')
    parts = output_parts(built[-1])
    assert len(parts) == 2 and [p["meta"].split(" · ")[0] for p in parts] == ["#1", "#3"]
    assert "This session has entries #1–#" in failure(shell, 'doc #2-#40 "Too far"')


def test_pinned_entries_come_with_the_users_notes(search_shell, built):
    shell = course(search_shell, 2)
    run_ok = shell.handle('note "ask about multi-head attention"').steps
    assert run_ok == [] or all(s.status == "ok" for s in run_ok)
    shell.handle("pin #2")
    saved(shell, 'doc pinned "Pinned"')
    data = built[-1]
    assert len(output_parts(data)) == 1 and output_parts(data)[0]["meta"].startswith("#2")
    notes = [p for s in data["sections"] for p in s["parts"] if p["type"] == "note"]
    assert [n["text"] for n in notes] == ["ask about multi-head attention"]


def test_a_new_document_never_overwrites_an_old_one_and_each_is_recorded(search_shell):
    shell = course(search_shell, 1)
    _, first = saved(shell, 'doc "Same"')
    _, second = saved(shell, 'doc "Same"')
    assert first.name == "Same.pdf" and second.name == "Same (2).pdf"
    assert docs_repo.count(shell.db.conn) == 2


def test_unsafe_titles_make_safe_file_names():
    assert file_name('RAG: what/why? <draft>') == "RAG what why draft"
    assert file_name("con") == "document con"
    assert file_name("  ...  ") == "document"
    assert len(file_name("x" * 300)) <= 80


# -- study notes --------------------------------------------------------------------------------------


def _flow(shell) -> DocWorkflow:
    shell.handle("path list")  # starts the shell's services
    return DocWorkflow(None, shell.services.graph.knowledge, None, shell.settings.home / "documents")


def _out(command: str, subject: str, title: str, body: str = "text") -> Output:
    return Output(command=command, title=title, subject=subject, blocks=[Paragraph(body)]).finalize()


def test_study_notes_group_by_concept_with_foundations_first(search_shell):
    shell = shell_with(search_shell, path=None)
    flow = _flow(shell)
    pieces = [
        Piece(_out("learn", "transformer", "transformer"), seq=1),
        Piece(_out("learn", "attention", "attention"), seq=2),
        Piece(_out("deep", "transformer", "transformer, in depth"), seq=3),
        Piece(_out("learn", "neural network", "neural network"), seq=4),
        Piece(_out("learn", "transformer", "transformer", body="newer"), seq=5),
    ]
    doc = flow.study_notes("Notes", pieces)
    names = [s.title for s in doc.sections]
    assert names.index("transformer") == len(names) - 1, "transformer builds on the others"
    assert set(names) == {"transformer", "attention", "artificial neural network"}, "one section per concept"
    main = doc.sections[-1]
    kept = [(p.output.command, p.output.blocks[0].text) for p in main.parts]
    assert kept == [("deep", "text"), ("learn", "newer")], "the later of two identical outputs is kept"
    assert doc.contents and doc.map is not None, "a session document opens with contents and a concept map"


def test_notes_go_next_to_the_concept_they_name_or_the_output_they_followed(search_shell):
    shell = shell_with(search_shell, path=None)
    doc = _flow(shell).study_notes("Notes", [
        Piece(_out("learn", "transformer", "transformer"), seq=1),
        Piece(_out("learn", "attention", "attention"), seq=2),
        NotePiece("Transformers stack attention layers", seq=3),
        NotePiece("remember to reread the second half", seq=4),
        Piece(_out("learn", "neural network", "neural network"), seq=5),
        NotePiece("the Transformer paper was 2017", seq=6),
    ])
    where = {p.text: s.title for s in doc.sections for p in s.parts if isinstance(p, NotePart)}
    assert where["Transformers stack attention layers"] == "attention", "names attention (and no other concept)"
    assert where["remember to reread the second half"] == "attention", "follows the attention output"
    assert where["the Transformer paper was 2017"] == "transformer"


def test_study_notes_label_sections_with_their_path_when_a_session_spans_several(search_shell, built):
    shell = course(search_shell, 1)
    run_ok(shell, "path create second")
    run_ok(shell, "teach attention")
    saved(shell, 'doc session "Both"')
    labels = {s["title"]: s["label"] for s in built[-1]["sections"]}
    assert labels["transformer"] == "study" and labels["attention"] == "second"


def test_doc_path_keeps_only_that_paths_entries_across_sessions(search_shell, built):
    shell = course(search_shell, 1)
    run_ok(shell, "session new other")
    run_ok(shell, "path create second")
    run_ok(shell, "teach attention")
    run_ok(shell, "switch study")
    run_ok(shell, "continue")
    saved(shell, 'doc path "Study path"')
    assert titles(built[-1]) == ["transformer"]
    assert len(output_parts(built[-1])) == 2, "lesson 1 (first session) and lesson 2 (second session)"


def test_doc_session_by_name_reaches_another_session(search_shell, built):
    shell = course(search_shell, 1)
    first = shell.services.workspace.current_session().name
    run_ok(shell, "session new later")
    saved(shell, f'doc session {first} "Earlier"')
    assert titles(built[-1]) == ["transformer"]
    assert "No session named" in failure(shell, 'doc session nowhere "X"')


# -- journal --------------------------------------------------------------------------------------------


def test_journal_is_chronological_with_dates_and_the_commands_typed(search_shell, built):
    shell = course(search_shell, 1)
    shell.handle('note "start with the basics"')
    run_ok(shell, "continue")
    saved(shell, 'doc session journal "Diary"')
    data = built[-1]
    assert re.match(r"\w+day, \d\d \w+ \d{4}$", data["sections"][0]["title"]), "sections are days"
    parts = data["sections"][0]["parts"]
    assert [p["type"] for p in parts] == ["output", "note", "output"]
    assert parts[0]["meta"].startswith("#1 · ") and parts[0]["meta"].endswith("teach transformer")
    assert parts[2]["meta"].endswith("continue")
    assert data["contents"] is True and "Learning journal" in data["subtitle"]


# -- layout, diagrams, pagination ---------------------------------------------------------------------


def _every_block(command: str) -> Output:
    out = Output(command=command, title=f"{command} sample", subject="RAG")
    out.blocks = [
        Heading("A heading [S1]", 1), Paragraph("Plain text with #set, $math$, <label>, @ref, \\ and ] [S1]."),
        Note("A hint"), Note("A warning", tone="warning"),
        ItemList([Item("One", "body [S1]", fields=[("why", "because")], children=[Item("One.one")])], title="List"),
        ItemList([Item("Card", "story")], style="cards"),
        ItemList([Item("Tree")], style="tree"),
        ItemList([Item("2017 Transformer", fields=[("year", "2017")]), Item("2018 BERT", fields=[("year", "2018")])],
                 style="timeline", title="When"),
        Steps(["first [S1]", "second"], title="Steps"),
        Table(["a", "b"], [["1", "2 [S1]"], ["only one cell"]], title="Table"),
    ]
    out.sources = [Source("S1", "A source", "https://example.org/a", publisher="Example")]
    return out.finalize()


def test_every_output_type_converts_to_the_template_and_builds(tmp_path):
    commands = sorted(set(LAYOUTS) | {"learn", "compare", "search", "recap"})
    doc = Document("All types", "outputs", sections=[Section(c, [Part(_every_block(c))]) for c in commands])
    data = to_data(doc)
    assert {p["layout"] for s in data["sections"] for p in s["parts"]} == {"lesson", "map", "cards", "default"}
    table = [b for b in data["sections"][0]["parts"][0]["blocks"] if b["type"] == "table"][0]
    assert all(len(row) == 2 for row in table["rows"]), "short rows are padded"
    assert build_pdf(data, {}, tmp_path / "all.pdf") >= len(commands) // 4


def test_text_from_sources_is_never_read_as_typst_markup(tmp_path):
    import typst

    out = Output(command="learn", title="x", subject="x",
                 blocks=[Paragraph('#metadata("injected") <injected> = Heading *bold* #pagebreak()')]).finalize()
    root = tmp_path / "root"
    root.mkdir()
    (root / "main.typ").write_text(template_text(), encoding="utf-8")
    (root / "doc.json").write_text(json.dumps(to_data(Document("T", "outputs", sections=[Section("s", [Part(out)])]))),
                                   encoding="utf-8")
    found = typst.query(str(root / "main.typ"), "<injected>", root=str(root), ignore_system_fonts=True)
    assert json.loads(found) == []


def test_long_documents_paginate(search_shell, built):
    shell = shell_with(search_shell, path=None)
    flow = _flow(shell)
    outputs = [_out("learn", f"topic {i}", f"Topic {i}", body="A long paragraph of study notes. " * 60)
               for i in range(25)]
    res = flow.make(Scope("line"), "Long", line_outputs=outputs, last_output=None, path_id=None, path_name=None)
    assert res.pages >= 5 and res.sections == 25


def test_a_foundation_tree_gets_a_concept_map_and_dated_lists_a_timeline(search_shell, built):
    shell = shell_with(search_shell, path=None)
    timeline = Output(command="archive", title="History", subject="NLP", blocks=[ItemList(
        [Item("Word2vec", fields=[("year", "2013")]), Item("Transformer", fields=[("year", "2017")]),
         Item("BERT", fields=[("year", "2018")])], style="timeline")]).finalize()
    res = _flow(shell).make(Scope("line"), "Maps", line_outputs=[sample_output(), timeline], last_output=None,
                            path_id=None, path_name=None)
    assert res.diagrams == 2
    figures = [f for p in output_parts(built[-1]) for f in p["figures"]]
    assert [f["file"] for f in figures] == ["map-1.png", "timeline-2.png"]
    assert all(text_of(f["caption"]) for f in figures), "every figure has a caption"


def test_the_concept_map_layers_foundations_before_what_builds_on_them():
    from vectorscout.documents.diagrams import layers

    level = layers(["a", "b", "c", "d"], [("a", "b"), ("b", "c"), ("c", "a")])  # a cycle
    assert set(level) == {"a", "b", "c", "d"} and level["d"] == 0, "every node placed; cycles cannot loop forever"
    assert layers(["x", "y", "z"], [("x", "y"), ("y", "z")]) == {"x": 0, "y": 1, "z": 2}


def test_a_course_document_has_a_concept_map_of_the_course(search_shell, built):
    shell = course(search_shell, 2)
    out, _ = saved(shell, 'doc session "Course"')
    data = built[-1]
    assert data["map"] is not None and "1 diagram" in out.blocks[1].text, "every teach document has a diagram"
    _, _ = saved(shell, 'teach transformer --restart > doc "Lesson one"')  # lesson 1 lists the plan
    assert [f["file"] for p in output_parts(built[-1]) for f in p["figures"]] == ["map-1.png"]


# -- review findings (2026-12-20) ------------------------------------------------------------------------


def test_study_notes_across_sessions_keep_reading_order_and_label_entries_with_their_session(search_shell):
    shell = shell_with(search_shell, path=None)
    flow = _flow(shell)
    a = [Piece(_out("learn", "transformer", f"transformer {i}"), seq=i, session="day one") for i in (1, 5)]
    b = [Piece(_out("deep", "transformer", "transformer, in depth"), seq=2, session="day two"),
         NotePiece("transformer notes from day two", seq=1, session="day two")]
    doc = flow.study_notes("Path", a + b)  # session order, as `doc path` collects them
    parts = doc.sections[0].parts
    assert [getattr(p, "text", None) or p.output.title for p in parts] == [
        "transformer 1", "transformer 5", "transformer, in depth", "transformer notes from day two"
    ], "entry numbers restart per session: reading order, not #n, decides"
    assert parts[-1].meta == "day two #1"


def test_doc_refuses_item_references_instead_of_making_one_copy_per_item(search_shell):
    shell = shell_with(search_shell)
    run_ok(shell, "teach transformer")
    message = failure(shell, "teach transformer > doc [1-2]")  # without the guard: two identical PDFs
    assert "takes no [n] reference" in message
    assert not list((shell.settings.home / "documents").glob("*.pdf"))


def test_a_document_is_still_made_when_the_knowledge_store_cannot_be_opened(search_shell, built):
    shell = course(search_shell, 1)

    def broken():
        raise RuntimeError("embedding model missing")

    shell.services._stack = None
    shell.services.stack_factory = broken
    out, _ = saved(shell, 'doc session "Without the store"')
    assert "Made without the knowledge store" in out.blocks[-1].text
    assert "embedding model missing" in out.blocks[-1].text
    assert len(output_parts(built[-1])) == 1 and built[-1]["bibliography"], "lessons and sources kept"


def test_a_tall_concept_map_wraps_and_never_prints_taller_than_the_page(tmp_path):
    from vectorscout.documents.diagrams import MAX_PRINT_HEIGHT_IN, TEXT_WIDTH_IN, concept_map, page_width

    nodes = [(f"c{i}", f"concept number {i}") for i in range(30)]  # no links: all in one level
    width, height = concept_map(nodes, [], tmp_path / "tall.png")
    share = page_width(width, height)
    printed_height = height * (share / 100 * TEXT_WIDTH_IN) / width
    assert printed_height <= MAX_PRINT_HEIGHT_IN and height < 9
    assert share >= 50, "wrapping keeps it wide enough to read"

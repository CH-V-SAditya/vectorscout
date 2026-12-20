"""`teach <concept>` and its controls `continue`, `skip`, `stop` (PLAN.md §3.4, Phase 8; docs/API_FLOW.md §6.6).

A fixed workflow, one lesson at a time:

1. Plan (no AI of its own): the concept's confirmed prerequisites from the graph (the same links `foundation`
   shows), direct ones plus one more level, at most MAX_FOUNDATIONS, in learning order. Foundations already
   `learned` in the active path are left out. The plan is stored (teach_runs), so the course survives a restart.
2. Lesson 1: what the concept is and a picture of how it works, with the foundations to come.
3. One lesson per foundation, each saying how it is used in the main concept and building on the lessons
   before it (their names and one-line descriptions, not their text).
4. The main lesson: the concept in parts, each naming the foundations it relies on.
5. A recap: the course in learning order with what was learned and skipped (no AI).

Each lesson is one AI call through the concept-command engine (evidence, checks, citations), saved in
output_cache: a resumed or repeated course replays saved lessons for free, and a skipped lesson is never paid for.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable

from vectorscout.ai.answers import TeachIntro, TeachLesson, TeachMain
from vectorscout.guidance.suggestions import quote
from vectorscout.rendering.citations import answer_problems
from vectorscout.rendering.model import Block, Heading, Item, ItemList, Note, Output, Paragraph
from vectorscout.storage.repos import cache as cache_repo
from vectorscout.storage.repos import teach as teach_repo
from vectorscout.storage.repos.concepts import ConceptRow
from vectorscout.storage.repos.teach import Lesson, TeachRun
from vectorscout.workflows.concept_commands import Answering, ConceptCommands, Subject, _loose, _marked

MAX_FOUNDATIONS = 6  # "at most about six lessons" (PLAN.md Phase 8)
DEPTH = 2  # direct prerequisites plus one level
CONTROLS = ["continue", "skip", "stop"]


class TeachError(Exception):
    """Shown to the user as the command's error."""


class TeachWorkflow:
    def __init__(self, engine: ConceptCommands, graphs, notify: Callable[[str], None] | None = None) -> None:
        self.engine = engine
        self.graphs = graphs  # GraphWorkflow
        self.notify = notify

    @property
    def conn(self):
        return self.engine.conn

    # -- commands ------------------------------------------------------------------------------------

    def start(self, subject: Subject, path_id: int | None, *, direct: bool = False, restart: bool = False) -> Output:
        row = subject.concept
        if row is None:
            raise TeachError(f"'{subject.text}' isn't a known concept yet, so there is no map of its foundations "
                             f"to teach from. Try: learn {quote(subject.text)} or search {quote(subject.text)}")
        running = teach_repo.active_run(self.conn, path_id, row.id)
        if running is not None and not restart:
            return self._show(running, running.current_index, resumed=True)
        if running is not None:
            teach_repo.set_status(self.conn, running.id, "stopped")
        run = teach_repo.create_run(self.conn, path_id, row.id, self._plan(row, path_id, direct))
        return self._show(run, 0)

    def advance(self, path_id: int | None, *, skip: bool = False) -> Output:
        """`continue`: the shown lesson is learned, show the next. `skip`: leave out the next lesson (no call).
        Nothing is saved until the next lesson is written, so a failed call leaves the course where it was."""
        run = self._running(path_id)
        shown = run.plan[run.current_index]
        index = run.current_index + 1
        if skip and index < len(run.plan):
            run = teach_repo.with_skipped(run, index)
            index += 1
        if index >= len(run.plan):
            out = self._recap(run, path_id, finishing=shown)
            teach_repo.save_progress(self.conn, run, len(run.plan) - 1, "completed")
            return out
        out = self._show(run, index)
        if path_id is not None and shown.kind != "intro":  # lesson 1 only introduces the main concept
            cache_repo.mark_concept(self.conn, path_id, shown.concept_id, "learned")
        teach_repo.save_progress(self.conn, run, index)
        return out

    def stop(self, path_id: int | None) -> Output:
        run = self._running(path_id)
        main = self._row(run.concept_id)
        out = Output(command="stop", title=f"Paused: {main.label}", subject=main.label)
        n = run.current_index + 1
        out.blocks.append(Note(f"Paused after lesson {n} of {len(run.plan)}. Your place is kept: type continue, or "
                               f"teach {quote(main.label)}, to go on."))
        out.suggestions = ["continue", f"foundation {quote(main.label)}"]
        return out.finalize()

    # -- plan ----------------------------------------------------------------------------------------

    def _plan(self, row: ConceptRow, path_id: int | None, direct: bool) -> list[Lesson]:
        depth = 1 if direct else DEPTH
        self.graphs.progress = self.notify
        try:
            graph = self.graphs.prerequisites(row.id, depth).graph
        finally:
            self.graphs.progress = None
        order = [c for c in (graph.order if graph is not None else []) if c != row.id]
        candidates = [c for c in order if graph.depth.get(c, depth + 1) <= depth]
        if path_id is not None:
            candidates = [c for c in candidates
                          if cache_repo.concept_status(self.conn, path_id, c) != "learned"]
        if len(candidates) > MAX_FOUNDATIONS:  # keep the closest foundations, then restore learning order
            rank = {c: i for i, c in enumerate(order)}
            keep = set(sorted(candidates, key=lambda c: (graph.depth.get(c, 0), rank[c]))[:MAX_FOUNDATIONS])
            candidates = [c for c in candidates if c in keep]
        return ([Lesson("intro", row.id)] + [Lesson("foundation", c) for c in candidates]
                + [Lesson("main", row.id)])

    # -- lessons -------------------------------------------------------------------------------------

    def _show(self, run: TeachRun, index: int, *, resumed: bool = False) -> Output:
        main = self._row(run.concept_id)
        lesson = run.plan[index]
        total = len(run.plan)
        name = {"intro": f"what {main.label} is", "main": main.label}.get(lesson.kind) \
            or self._row(lesson.concept_id).label
        written = self._lesson(run, index, main)
        out = Output(command="teach", title=f"Lesson {index + 1} of {total}: {name}", subject=main.label)
        out.blocks.append(Paragraph(_progress(index + 1, total)))
        if resumed:
            out.blocks.append(Note(f"Resuming your course on {main.label}. (teach {quote(main.label)} --restart "
                                   "starts over.)"))
        out.blocks += written.blocks
        out.sources = written.sources
        if lesson.kind == "intro":
            out.blocks += self._plan_blocks(run, main)
        out.blocks.append(Note(self._next_line(run, index)))
        out.suggestions = CONTROLS if index + 1 < total else ["continue", "stop"]
        if run.path_id is not None:
            cache_repo.mark_concept(self.conn, run.path_id, lesson.concept_id, "learning")
        return out.finalize()

    def _lesson(self, run: TeachRun, index: int, main: ConceptRow) -> Output:
        lesson = run.plan[index]
        foundations = [self._row(x.concept_id) for x in run.plan if x.kind == "foundation"]
        subject_row = self._row(lesson.concept_id)
        subject = Subject(subject_row.label, subject_row)
        gathered = self.engine.gather(subject, run.path_id)
        names = ", ".join(f.label for f in foundations) or "none"
        if lesson.kind == "intro":
            job = Answering(cache_as="teach.intro", key=main.id, template="teach", schema=TeachIntro,
                            check=_check_intro, layout=_intro_blocks, title=main.label, subject=subject,
                            task=(f'teach "{main.label}": lesson 1, what it is and an intuitive picture of how it '
                                  f"works. The foundations taught next: {names}."))
            return self.engine.answer(job, gathered, saved_note=False)
        if lesson.kind == "main":
            listed = "\n".join(f"- {f.label}: {f.description or 'no description'}" for f in foundations)
            labels = {f.label.lower() for f in foundations}
            job = Answering(cache_as="teach.main", key=main.id, template="teach", schema=TeachMain,
                            check=lambda a, allowed: _check_main(a, allowed, labels), layout=_main_blocks,
                            title=main.label, subject=subject,
                            task=(f'teach "{main.label}": the final lesson, the concept itself. Foundations taught '
                                  f"(use exactly these names in builds_on):\n{listed or '- none'}"))
            plan_key = hashlib.sha256("|".join(f.id for f in foundations).encode()).hexdigest()[:8]
            return self.engine.answer(job, gathered, saved_note=False,
                                      fingerprint=f"{gathered.fingerprint}:{plan_key}")
        before = [self._row(x.concept_id) for x in run.plan[1:index] if x.kind == "foundation" and not x.skipped]
        taught = "\n".join(f"- {b.label}: {b.description or 'no description'}" for b in before) or "- none yet"
        job = Answering(cache_as="teach.lesson", key=f"{subject_row.id}|{main.id}", template="teach",
                        schema=TeachLesson, check=_check_lesson,
                        layout=lambda a: _lesson_blocks(a, main.label), title=subject_row.label, subject=subject,
                        task=(f'teach "{main.label}": lesson {index + 1} of {len(run.plan)} is the foundation '
                              f'"{subject_row.label}". Say how it is used in {main.label}.\n'
                              f"Lessons already taught:\n{taught}"))
        return self.engine.answer(job, gathered, saved_note=False)

    def _plan_blocks(self, run: TeachRun, main: ConceptRow) -> list[Block]:
        foundations = [x for x in run.plan if x.kind == "foundation"]
        if not foundations:
            return [Note(f"No confirmed foundations for {main.label} yet (or you have learned them all in this "
                         f"path), so the course goes straight to {main.label} itself.")]
        items = [Item(r.label, body=r.description or "", concept_id=r.id)
                 for r in (self._row(x.concept_id) for x in foundations)]
        return [ItemList(items, title="Foundations, in learning order", style="list")]

    def _next_line(self, run: TeachRun, index: int) -> str:
        if index + 1 >= len(run.plan):
            return "That was the last lesson. Type continue for the recap, or stop."
        nxt = run.plan[index + 1]
        name = self._row(nxt.concept_id).label
        what = f"{name} itself" if nxt.kind == "main" else name
        return f"Next: lesson {index + 2}, {what}. Type continue, skip (to leave it out) or stop."

    def _recap(self, run: TeachRun, path_id: int | None, finishing: Lesson | None = None) -> Output:
        main = self._row(run.concept_id)
        if path_id is not None and finishing is not None and finishing.kind != "intro":
            cache_repo.mark_concept(self.conn, path_id, finishing.concept_id, "learned")
        out = Output(command="teach", title=f"Recap: {main.label}", subject=main.label)
        items = []
        for x in run.plan:
            if x.kind == "intro":
                continue
            row = self._row(x.concept_id)
            status = "skipped" if x.skipped else (
                cache_repo.concept_status(self.conn, path_id, row.id) if path_id is not None else None) or "taught"
            items.append(Item(row.label, body=row.description or "", concept_id=row.id, fields=[("status", status)]))
        out.blocks.append(Paragraph("Learning order: " + " → ".join(i.label for i in items)))
        out.blocks.append(ItemList(items, style="list"))
        if any(x.skipped for x in run.plan):
            out.blocks.append(Note("Skipped lessons can be read any time: learn > [n]."))
        q = quote(main.label)
        out.suggestions = [f"working {q}", f"deep {q}", f"jargon {q}", f"foundation {q}"]
        return out.finalize()

    # -- helpers -------------------------------------------------------------------------------------

    def _running(self, path_id: int | None) -> TeachRun:
        run = teach_repo.active_run(self.conn, path_id)
        if run is None:
            raise TeachError("No course in progress here. Start one: teach <concept>")
        return run

    def _row(self, concept_id: str) -> ConceptRow:
        row = self.engine.knowledge.concepts.get(concept_id)
        if row is None:
            raise TeachError(f"Unknown concept {concept_id}.")
        return row


def _progress(n: int, total: int) -> str:
    return f"{'■' * n}{'□' * (total - n)}  {n}/{total}"


# -- checks and layouts --------------------------------------------------------------------------------


def _check_intro(a: TeachIntro, allowed: set[str]) -> list[str]:
    return answer_problems(a.definition, allowed) + answer_problems(a.picture, allowed)


def _check_lesson(a: TeachLesson, allowed: set[str]) -> list[str]:
    return (answer_problems(a.lesson, allowed) + _loose(a.connection, allowed, "the connection")
            + _loose(a.example, allowed, "the example"))


def _check_main(a: TeachMain, allowed: set[str], foundations: set[str]) -> list[str]:
    problems = answer_problems(a.overview, allowed)
    if not 2 <= len(a.parts) <= 6:
        problems.append("give 3 to 5 parts")
    for part in a.parts:
        problems += _marked(part.text, allowed, f'"{part.name}"')
        unknown = [b for b in part.builds_on if b.lower() not in foundations]
        if unknown:
            problems.append(f'"{part.name}" builds on {", ".join(unknown)}, which is not one of the listed '
                            "foundations; use their exact names or leave builds_on empty")
    return problems


def _intro_blocks(a: TeachIntro) -> list[Block]:
    return [Heading("What it is", 2), Paragraph(a.definition), Heading("How it works, in one picture", 2),
            Paragraph(a.picture)]


def _lesson_blocks(a: TeachLesson, main: str) -> list[Block]:
    return [Paragraph(a.lesson), Heading(f"How it connects to {main}", 2), Paragraph(a.connection),
            Paragraph(f"Example: {a.example}")]


def _main_blocks(a: TeachMain) -> list[Block]:
    items = [Item(p.name, body=p.text, fields=[("builds on", ", ".join(p.builds_on))] if p.builds_on else [])
             for p in a.parts]
    return [Paragraph(a.overview), ItemList(items, style="list")]

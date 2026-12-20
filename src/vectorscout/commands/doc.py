"""`doc`: a PDF from this line's outputs, session entries or whole sessions (Phase 9, PLAN.md §3.11).

    ... > doc "<title>"              the outputs earlier on this line (also after &&)
    doc "<title>"                    the last output
    doc #3-#7 "<title>"              session entries
    doc pinned "<title>"             pinned entries and the user's notes
    doc session [journal] [<name>] "<title>"   a whole session: study notes, or a dated journal
    doc path "<title>"               every session of the active path, as study notes

The title is optional; without one the document is named after its content.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from vectorscout.commands.context import CommandContext, CommandError
from vectorscout.rendering.model import Note, Output, Paragraph
from vectorscout.syntax import ParseError, Token, parse_entry_ref

if TYPE_CHECKING:
    from vectorscout.workflows.doc import DocResult, Scope

USAGE = 'doc [session [journal] [name] | pinned | path | #a-#b] ["<title>"]'


def parse(tokens: list[Token]) -> tuple[Scope, str | None]:
    """The scope and title of a `doc` line. Raises CommandError with the usage."""
    from vectorscout.workflows.doc import Scope

    quoted = [t.text for t in tokens if t.quoted]
    words = [t.text for t in tokens if not t.quoted]
    title = quoted[-1] if quoted else None
    extra = quoted[:-1]
    if not words:
        if extra:
            raise CommandError(f"Give one title in quotes. Usage: {USAGE}")
        return Scope("line"), title
    head = words[0].lower()
    if head == "session":
        rest = words[1:]
        journal = any(w.lower() == "journal" for w in rest)
        name = " ".join([w for w in rest if w.lower() != "journal"] + extra) or None
        return Scope("session", "journal" if journal else "study_notes", session_name=name), title
    if len(words) > 1 or extra:
        raise CommandError(f"Put the title in quotes. Usage: {USAGE}")
    if head == "pinned":
        return Scope("pinned"), title
    if head == "path":
        return Scope("path", "study_notes"), title
    if head.startswith("#"):
        try:
            ref = parse_entry_ref(words[0])
        except ParseError as exc:
            raise CommandError(str(exc)) from None
        if ref is None:
            raise CommandError(f"'{words[0]}' is not a session entry. Use #n or #a-#b, like: doc #2-#5 \"Notes\"")
        return Scope("entries", start=ref.start, end=ref.end), title
    raise CommandError(f'Put the title in quotes: doc "{" ".join(words)}". Usage: {USAGE}')


def _result(res: DocResult) -> Output:
    out = Output(command="doc", title=f"Saved: {res.title}", sets_context=False)
    out.blocks.append(Paragraph(str(res.file)))
    pieces = [f"{res.pages} page{'s' if res.pages != 1 else ''}",
              f"{res.sections} section{'s' if res.sections != 1 else ''}",
              f"{res.sources} source{'s' if res.sources != 1 else ''}"]
    if res.diagrams:
        pieces.append(f"{res.diagrams} diagram{'s' if res.diagrams != 1 else ''}")
    if res.images:
        pieces.append(f"{res.images} image{'s' if res.images != 1 else ''}")
    out.blocks.append(Note(" · ".join(pieces)))
    if res.left_out:
        out.blocks.append(Note(f"Made without the knowledge store (no foundations-first order, links between concepts "
                               f"or images): {res.left_out}.", tone="warning"))
    if res.skipped_images:
        shown = "; ".join(res.skipped_images[:3]) + ("…" if len(res.skipped_images) > 3 else "")
        out.blocks.append(Note(f"{len(res.skipped_images)} image(s) left out: {shown}", tone="warning"))
    return out


def cmd_doc(ctx: CommandContext) -> Output:
    from vectorscout.workflows.doc import DocError, DocWorkflow
    from vectorscout.workflows.workspace import WorkspaceError

    if ctx.step.target is not None:  # the executor would make one identical document per item
        raise CommandError('`doc` takes no [n] reference: it uses the outputs before it on the line. '
                           'Example: scan > doc "Stories"')
    scope, title = parse(list(ctx.step.args))
    folder = ctx.services.documents_dir
    if folder is None:
        raise CommandError("`doc` needs a documents folder, which is unavailable in this run.")

    def connect():
        graphs = ctx.services.graph  # builds the shell's stack on first use
        return (graphs.knowledge, graphs.fetch) if graphs is not None else (None, None)

    flow = DocWorkflow(ctx.services.workspace, None, None, folder, ctx.services.notify, connect=connect)
    path = ctx.state.path
    try:
        res = flow.make(scope, title, line_outputs=ctx.line_outputs, last_output=ctx.state.last_output,
                        path_id=path.id if path else None, path_name=path.name if path else None)
    except (DocError, WorkspaceError) as exc:
        raise CommandError(str(exc)) from exc
    return _result(res)


HANDLERS = {"doc": cmd_doc}

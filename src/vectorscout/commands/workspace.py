"""Workspace commands: path, switch, session, note, pin, recall (PLAN.md §3.4, §3.8–3.9).

Handlers parse arguments and call `workflows.workspace.Workspace`; they hold
no SQL. Every result is an Output.
"""

from __future__ import annotations

import datetime as dt
import functools
import re
from collections.abc import Callable

from vectorscout.commands.context import CommandContext, CommandError
from vectorscout.rendering.model import Item, ItemList, Note, Output, Paragraph
from vectorscout.syntax import ParseError, parse_entry_ref
from vectorscout.workflows.workspace import TimelineEntry, Workspace, WorkspaceError

_CITATION = re.compile(r"\[S(\d+)\]")


def _safe(text: str) -> str:
    """User text shown back must never look like a citation marker."""
    return _CITATION.sub(r"(S\1)", text)


def _when(timestamp: str) -> str:
    """Stored times are UTC (DATABASE.md §1); show them in the user's local time."""
    try:
        moment = dt.datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError:
        return timestamp[:16].replace("T", " ")
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")


def _handles_errors(fn: Callable[[CommandContext], Output | None]) -> Callable[[CommandContext], Output | None]:
    @functools.wraps(fn)
    def wrapper(ctx: CommandContext) -> Output | None:
        try:
            return fn(ctx)
        except WorkspaceError as exc:
            raise CommandError(str(exc)) from None

    return wrapper


def _ws(ctx: CommandContext) -> Workspace:
    if ctx.services.workspace is None:
        raise CommandError("Paths and sessions need the database, which is not available.")
    return ctx.services.workspace


def _words(ctx: CommandContext) -> list[str]:
    """Arguments after the subcommand, with quoted names kept together."""
    return [tok.text for tok in ctx.step.args[1:]]


def _merge_args(ctx: CommandContext, what: str) -> tuple[str, str, str]:
    words = _words(ctx)
    if len(words) != 4 or words[2].lower() != "as":
        raise CommandError(f'Usage: {what} merge <a> <b> as <name> (quote names with spaces: "my topic")')
    return words[0], words[1], words[3]


def _message(command: str, text: str, *suggestions: str) -> Output:
    return Output(command=command, blocks=[Paragraph(text)], suggestions=list(suggestions), sets_context=False)


# -- path ------------------------------------------------------------------------


@_handles_errors
def cmd_path(ctx: CommandContext) -> Output:
    ws, sub = _ws(ctx), ctx.args.subcommand
    if sub == "create":
        path = ws.create_path(" ".join(_words(ctx)))
        return _message("path", f"Created path {path.name} and switched to it.", "path list")
    if sub == "list":
        rest = ctx.args.rest.lower()
        if rest not in ("", "all"):
            raise CommandError("Usage: path list [all]")
        return _path_list(ws, include_archived=rest == "all")
    if sub == "merge":
        a, b, name = _merge_args(ctx, "path")
        a_row, b_row, merged = ws.merge_paths(a, b, name)
        return _message(
            "path",
            f"Merged {a_row.name} and {b_row.name} into {merged.name}. The originals are archived; "
            f"undo with: path restore {merged.name}",
            "path list all",
        )
    if sub == "restore":
        name = " ".join(_words(ctx))
        restored = ws.restore_path(name)
        names = " and ".join(p.name for p in restored)
        return _message("path", f"Restored {names}; {name} is archived.", "path list")
    raise CommandError("Usage: path create|list|merge|restore ...")  # pragma: no cover


def _path_list(ws: Workspace, include_archived: bool) -> Output:
    summaries = ws.list_paths(include_archived)
    out = Output(command="path", title="Paths")
    if not summaries:
        out.blocks.append(Paragraph("No paths yet. Create one with: path create <name>"))
        return out
    current = ws.state.path.id if ws.state.path else None
    items = []
    for summary in summaries:
        path = summary.path
        label = path.name + (" (current)" if path.id == current else "") + (" (archived)" if path.archived else "")
        fields = [("documents", str(summary.documents)), ("sessions", str(summary.sessions)),
                  ("created", _when(path.created_at)[:10])]
        items.append(Item(label, fields=fields, concept=path.name))
    out.blocks.append(ItemList(items=items))
    out.suggestions = ["switch > [1]"] if any(not s.path.archived for s in summaries) else []
    return out


# -- switch ----------------------------------------------------------------------


@_handles_errors
def cmd_switch(ctx: CommandContext) -> Output | None:
    ws = _ws(ctx)
    name = ctx.subject or ctx.args.text
    if not name:
        options = ws.path_names()
        if not options:
            raise CommandError("No paths yet. Create one with: path create <name>")
        name = ctx.services.ui.choose("Switch to which path?", options)
        if name is None:
            return _message("switch", "No path chosen. Switch directly with: switch <name>")
    path = ws.switch(name)
    return _message("switch", f"Switch successful: switched to {path.name} path")


# -- session ---------------------------------------------------------------------


def _timeline_items(entries: list[TimelineEntry]) -> list[Item]:
    items = []
    for t in entries:
        e = t.entry
        label = f"#{e.seq}  " + (f"note: {e.typed_text}" if e.kind == "note" else e.typed_text)
        fields: list[tuple[str, str]] = []
        if e.line_text:
            fields.append(("ran", _safe(e.line_text)))
        if e.status not in ("ok",) and e.kind == "command":
            fields.append(("status", e.status))
        if e.path_name:
            fields.append(("path", e.path_name))
        fields.append(("when", _when(e.created_at)))
        if e.pinned:
            fields.append(("pinned", "yes"))
        if e.original_ref:
            fields.append(("from", e.original_ref))
        subject = next((s.args.get("text") for s in t.steps if s.args.get("text")), None)
        items.append(Item(_safe(label), body=_safe(t.preview), fields=fields, concept=subject))
    return items


def _timeline(command: str, title: str, entries: list[TimelineEntry], empty: str) -> Output:
    out = Output(command=command, title=title)
    if entries:
        out.blocks.append(ItemList(items=_timeline_items(entries), style="timeline"))
    else:
        out.blocks.append(Paragraph(empty))
    return out


@_handles_errors
def cmd_session(ctx: CommandContext) -> Output | None:
    ws, sub = _ws(ctx), ctx.args.subcommand
    words = _words(ctx)
    name = " ".join(words)
    match sub:
        case "new":
            session = ws.new_session(name)
            return _message("session", f"Started session {session.name}. Everything you run is recorded in it.")
        case "open":
            session, preview = ws.open_session(name)
            out = _timeline("session", f"Session {session.name}", preview, "This session has no entries yet.")
            out.blocks.insert(0, Paragraph(f"Opened session {session.name}; references like [1] point to its "
                                           "last output again." if ctx.state.last_output else
                                           f"Opened session {session.name}."))
            out.suggestions = ["session show"]
            out.sets_context = False  # references keep pointing to the session's last output
            return out
        case "list":
            if name.lower() not in ("", "all"):
                raise CommandError("Usage: session list [all]")
            return _session_list(ws, include_all=name.lower() == "all")
        case "show":
            session = ws.current_session()
            return _timeline("session", f"Session {session.name}", ws.timeline(session.id),
                             'Nothing recorded yet. Commands you run, and notes (note "..."), appear here.')
        case "rename":
            old, renamed = ws.rename_session(name)
            return _message("session", f"Renamed session {old} to {renamed.name}.")
        case "delete":
            session, count, originals = ws.describe_delete(name)
            extra = f" Its originals ({', '.join(s.name for s in originals)}) will be restored." if originals else ""
            question = f"Delete session {session.name} and its {count} entries? This cannot be undone.{extra}"
            if not ctx.services.ui.confirm(question):
                return _message("session", "Kept the session.")
            ws.delete_session(session)
            return _message("session", f"Deleted session {session.name}.")
        case "merge":
            a, b, new = _merge_args(ctx, "session")
            a_row, b_row, merged = ws.merge_sessions(a, b, new)
            return _message(
                "session",
                f"Merged {a_row.name} and {b_row.name} into {merged.name}, entries in time order. "
                f"The originals are archived; undo with: session restore {merged.name}",
                "session show",
            )
        case "restore":
            restored = ws.restore_session(name)
            return _message("session", f"Restored {' and '.join(s.name for s in restored)}; {name} is archived.")
        case "link" | "unlink":
            if len(words) != 2:
                raise CommandError(f'Usage: session {sub} <session> <path> (quote names with spaces)')
            session, path = ws.link_session(words[0], words[1], unlink=sub == "unlink")
            verb = "Linked" if sub == "link" else "Unlinked"
            prep = "to" if sub == "link" else "from"
            return _message("session", f"{verb} session {session.name} {prep} path {path.name}.")
    raise CommandError("Unknown session action.")  # pragma: no cover


def _session_list(ws: Workspace, include_all: bool) -> Output:
    summaries = ws.list_sessions(include_all)
    scoped = not include_all and ws.state.path is not None
    title = f"Sessions linked to {ws.state.path.name}" if scoped and ws.state.path else "Sessions"
    out = Output(command="session", title=title)
    if not summaries:
        out.blocks.append(Paragraph("No sessions yet. Start one with: session new <name>"))
        return out
    current = ws.state.session.id if ws.state.session else None
    items = []
    for s in summaries:
        row = s.session
        label = row.name + (" (current)" if row.id == current else "") + (" (archived)" if row.archived else "")
        fields = [("entries", str(s.entries)), ("last active", _when(row.last_active_at))]
        if s.paths:
            fields.append(("paths", ", ".join(s.paths)))
        items.append(Item(label, fields=fields, concept=row.name))
    out.blocks.append(ItemList(items=items))
    if scoped:
        out.blocks.append(Note("Sessions from other paths: session list all"))
    return out


# -- note, pin, recall -----------------------------------------------------------


@_handles_errors
def cmd_note(ctx: CommandContext) -> Output:
    seq = _ws(ctx).note(ctx.args.text or ctx.subject or "")
    return _message("note", f"Noted as #{seq}.")


@_handles_errors
def cmd_pin(ctx: CommandContext) -> Output:
    raw = ctx.args.raw
    if len(raw) > 1:
        raise CommandError("Usage: pin [#n] or pin #3-#5")
    ref = None
    if raw:
        try:
            ref = parse_entry_ref(raw[0])
        except ParseError as exc:
            raise CommandError(str(exc)) from None
        if ref is None:
            raise CommandError(f"'{raw[0]}' is not a session entry. Use #n, like: pin #4")
    pinned = _ws(ctx).pin(ref)
    shown = f"#{pinned[0]}" if len(pinned) == 1 else f"#{pinned[0]}–#{pinned[-1]}"
    return _message("pin", f"Pinned {shown}.")


@_handles_errors
def cmd_recall(ctx: CommandContext) -> Output:
    ws = _ws(ctx)
    text = (ctx.args.text or ctx.subject or "").strip()
    everywhere = text.lower() == "all" or text.lower().startswith("all ")
    if everywhere:
        text = text[3:].strip()
    hits = ws.recall(text, everywhere=everywhere)
    scope = "all sessions" if everywhere or ws.state.path is None else f"sessions linked to {ws.state.path.name}"
    out = Output(command="recall", title=f"Recall: {_safe(text)}", subject=text)
    if not hits:
        out.blocks.append(Paragraph(f"Nothing in {scope} mentions {_safe(text)} yet."))
        if not everywhere and ws.state.path is not None:
            out.suggestions = [f'recall all "{text}"']
        return out
    items = []
    for hit in hits:
        e = hit.entry
        what = f"note: {e.typed_text}" if e.kind == "note" else e.typed_text
        fields = [("when", _when(e.created_at))]
        if e.path_name:
            fields.append(("path", e.path_name))
        items.append(Item(_safe(f"{hit.session_name} #{e.seq}  {what}"), fields=fields))
    out.blocks.append(ItemList(items=items, style="timeline"))
    out.blocks.append(Note(f"Searched {scope}."))
    return out


HANDLERS: dict[str, Callable[[CommandContext], Output | None]] = {
    "path": cmd_path,
    "switch": cmd_switch,
    "session": cmd_session,
    "note": cmd_note,
    "pin": cmd_pin,
    "recall": cmd_recall,
}

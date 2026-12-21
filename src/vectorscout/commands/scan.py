"""`scan`, `focus <topic>` and `source add|list|remove` (Phase 4)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from vectorscout.commands.context import CommandContext, CommandError
from vectorscout.commands.workspace import _when
from vectorscout.guidance.suggestions import quote
from vectorscout.rendering.model import Note, Output, Table

if TYPE_CHECKING:  # the workflows load on first use, not at start-up (about 0.7 s: fetch, AI schemas)
    from vectorscout.workflows.sources import SourceInfo


def _need(workflow, what: str):
    if workflow is None:
        raise CommandError(f"{what} needs the database, which is unavailable in this run.")
    return workflow


def cmd_scan(ctx: CommandContext) -> Output:
    if ctx.args.subcommand == "week":
        from vectorscout.commands.research import guarded, workflow

        _need(ctx.services.scan, "scan week")
        flow = workflow(ctx)
        return guarded(flow.scan_week)
    out = _need(ctx.services.scan, "scan").run_scan()
    if out.sources:
        out.suggestions = ["deep > [1]", "expand > [1]", "source list"]
    return out


def cmd_focus(ctx: CommandContext) -> Output:
    from vectorscout.workflows.scan import ScanError

    try:
        out = _need(ctx.services.scan, "focus").run_focus(ctx.subject or "")
    except ScanError as exc:
        raise CommandError(str(exc)) from exc
    topic = out.subject or ""
    out.suggestions = (["deep > [1]", f"expand {quote(topic)}"] if out.sources
                       else [f"search {quote(topic)}", f"expand {quote(topic)}"])
    return out


def cmd_source(ctx: CommandContext) -> Output:
    from vectorscout.workflows.sources import SourceError

    workflow = _need(ctx.services.sources, "source")
    sub, rest = ctx.args.subcommand, ctx.args.rest
    try:
        if sub == "add":
            added = workflow.add(rest, ctx.services.ui.confirm)
            if added is None:
                return _message("Not followed.", "source list")
            text = (f"Following {added.name}. {added.stored} item{'s' if added.stored != 1 else ''} stored; "
                    f"checked every {added.interval_h} hours when you scan.")
            return _message(text, "scan")
        if sub == "remove":
            if not rest.strip():
                raise CommandError("Usage: source remove <name>   (see: source list)")
            name, url = workflow.remove(rest)
            return _message(f"Stopped following {name}; its stored items stay. Follow it again with: "
                            f"source add {url}", "source list")
        if sub == "list":
            return _source_list(workflow.list())
    except SourceError as exc:
        raise CommandError(str(exc)) from exc
    raise CommandError("Usage: source add <url> | source list | source remove <name>")


def _message(text: str, suggestion: str) -> Output:
    out = Output(command="source", title=None, sets_context=False)
    out.blocks.append(Note(text))
    out.suggestions = [suggestion]
    return out


KIND_NAMES = {"rss": "RSS", "atom": "Atom", "wordpress": "WordPress", "arxiv_rss": "arXiv list",
              "hf_daily_papers": "HF papers"}


def _status(s: SourceInfo) -> str:
    if s.state == "paused":
        return f"paused after {s.failure_count} failures"
    if s.last_polled_at is None:
        return "not fetched yet"
    if s.failure_count:
        return f"failing ({s.failure_count}×, last {s.last_status or 'no answer'})"
    return "unchanged (304)" if s.last_status == 304 else "ok"


def _source_list(sources: list[SourceInfo]) -> Output:
    out = Output(command="source", title="Followed sources", sets_context=False)
    if not sources:
        out.blocks.append(Note("No sources followed. Add one: source add <url>"))
        return out
    rows = [[s.name + (" (default)" if s.is_default else ""), KIND_NAMES.get(s.kind, s.kind),
             _when(s.last_polled_at) if s.last_polled_at else "never", _status(s), _when(s.next_poll_at),
             str(s.documents)] for s in sources]
    out.blocks.append(Table(["Source", "Type", "Last fetched", "Status", "Next check", "Items"], rows))
    out.suggestions = ["scan", "source add <url>"]
    return out


HANDLERS = {"scan": cmd_scan, "focus": cmd_focus, "source": cmd_source}

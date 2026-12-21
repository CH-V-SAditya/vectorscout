"""`expand`, `archive` and `whatif` (Phase 10). `scan week` is handled with `scan` (commands/scan.py)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from vectorscout.commands.concept import REFRESH, _engine, _path_id, _text_and_flags
from vectorscout.commands.context import CommandContext, CommandError
from vectorscout.rendering.model import Output

if TYPE_CHECKING:  # loads on first use, not at start-up
    from vectorscout.workflows.research import ResearchWorkflow


def workflow(ctx: CommandContext) -> ResearchWorkflow:
    from vectorscout.workflows.research import ResearchWorkflow

    engine = _engine(ctx)
    search = ctx.services.search
    scan = ctx.services.scan
    clock = {"now": scan.now} if scan is not None else {}  # one clock for scan and research (tests pin it)
    return ResearchWorkflow(engine, search.concepts if search is not None else None, scan, ctx.services.notify,
                            **clock)


def guarded(run) -> Output:
    from vectorscout.workflows.concept_commands import ConceptCommandError
    from vectorscout.workflows.research import ResearchError

    try:
        return run()
    except (ResearchError, ConceptCommandError) as exc:
        raise CommandError(str(exc)) from exc


def _on_subject(method: str):
    def handler(ctx: CommandContext) -> Output:
        flow = workflow(ctx)
        text, flags = _text_and_flags(ctx, {REFRESH})

        def run() -> Output:
            subject = flow.engine.subject(text, ctx.item.concept_id if ctx.item else None, ctx.services.ui.choose)
            return getattr(flow, method)(subject, _path_id(ctx), refresh=REFRESH in flags)

        return guarded(run)

    return handler


def cmd_whatif(ctx: CommandContext) -> Output:
    flow = workflow(ctx)
    text, flags = _text_and_flags(ctx, {REFRESH})
    return guarded(lambda: flow.whatif(text, _path_id(ctx), refresh=REFRESH in flags))


HANDLERS = {"expand": _on_subject("expand"), "archive": _on_subject("archive"), "whatif": cmd_whatif}

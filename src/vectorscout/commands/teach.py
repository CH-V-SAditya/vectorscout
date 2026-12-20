"""`teach` and its controls `continue`, `skip`, `stop` (Phase 8)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from vectorscout.commands.concept import _engine, _path_id, _text_and_flags
from vectorscout.commands.context import CommandContext, CommandError
from vectorscout.rendering.model import Output

if TYPE_CHECKING:
    from vectorscout.workflows.teach import TeachWorkflow

DIRECT = "--direct"
RESTART = "--restart"


def _workflow(ctx: CommandContext) -> TeachWorkflow:
    from vectorscout.workflows.teach import TeachWorkflow

    return TeachWorkflow(_engine(ctx), ctx.services.graph, ctx.services.notify)


def _guarded(run):
    from vectorscout.workflows.concept_commands import ConceptCommandError
    from vectorscout.workflows.teach import TeachError

    try:
        return run()
    except (TeachError, ConceptCommandError) as exc:
        raise CommandError(str(exc)) from exc


def cmd_teach(ctx: CommandContext) -> Output:
    flow = _workflow(ctx)
    text, flags = _text_and_flags(ctx, {DIRECT, RESTART})

    def run() -> Output:
        subject = flow.engine.subject(text, ctx.item.concept_id if ctx.item else None, ctx.services.ui.choose)
        return flow.start(subject, _path_id(ctx), direct=DIRECT in flags, restart=RESTART in flags)

    return _guarded(run)


def cmd_continue(ctx: CommandContext) -> Output:
    return _guarded(lambda: _workflow(ctx).advance(_path_id(ctx)))


def cmd_skip(ctx: CommandContext) -> Output:
    return _guarded(lambda: _workflow(ctx).advance(_path_id(ctx), skip=True))


def cmd_stop(ctx: CommandContext) -> Output:
    return _guarded(lambda: _workflow(ctx).stop(_path_id(ctx)))


HANDLERS = {"teach": cmd_teach, "continue": cmd_continue, "skip": cmd_skip, "stop": cmd_stop}

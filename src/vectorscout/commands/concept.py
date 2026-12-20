"""`isolate`, `learn`, `explain`, `deep`, `working`, `compare` and `ask` (Phase 7)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from vectorscout.commands.context import CommandContext, CommandError
from vectorscout.rendering.model import Output

if TYPE_CHECKING:  # loads on first use, not at start-up
    from vectorscout.workflows.concept_commands import ConceptCommands

REFRESH = "--refresh"


def _engine(ctx: CommandContext) -> ConceptCommands:
    from vectorscout.workflows.concept_commands import ConceptCommands

    graphs = ctx.services.graph
    if graphs is None:
        raise CommandError(f"`{ctx.step.name}` needs the database, which is unavailable in this run.")
    return ConceptCommands(graphs.knowledge, graphs.fetch, graphs.ai, graphs.graph)


def _text_and_flags(ctx: CommandContext, allowed: set[str]) -> tuple[str, set[str]]:
    flags = {t.text.lower() for t in ctx.step.args if not t.quoted and t.text.startswith("--")}
    unknown = flags - allowed
    if unknown:
        hint = f" Use: {', '.join(sorted(allowed))}." if allowed else ""
        raise CommandError(f"Unknown option {', '.join(sorted(unknown))} for `{ctx.step.name}`.{hint}")
    if ctx.item is not None or not ctx.step.args:
        return ctx.subject or "", flags
    return " ".join(t.text for t in ctx.step.args if t.quoted or not t.text.startswith("--")), flags


def _path_id(ctx: CommandContext) -> int | None:
    return ctx.state.path.id if ctx.state.path is not None else None


def _concept_command(ctx: CommandContext) -> Output:
    from vectorscout.workflows.concept_commands import ConceptCommandError

    engine = _engine(ctx)
    text, flags = _text_and_flags(ctx, {REFRESH})
    try:
        subject = engine.subject(text, ctx.item.concept_id if ctx.item else None, ctx.services.ui.choose)
        return engine.run(ctx.step.name.lower(), subject, _path_id(ctx), refresh=REFRESH in flags)
    except ConceptCommandError as exc:
        raise CommandError(str(exc)) from exc


def cmd_compare(ctx: CommandContext) -> Output:
    from vectorscout.workflows.concept_commands import ConceptCommandError

    engine = _engine(ctx)
    try:
        left = engine.subject(ctx.args.left, choose=ctx.services.ui.choose)
        right = engine.subject(ctx.args.right, choose=ctx.services.ui.choose)
        return engine.compare(left, right, _path_id(ctx))
    except ConceptCommandError as exc:
        raise CommandError(str(exc)) from exc


def cmd_ask(ctx: CommandContext) -> Output:
    from vectorscout.workflows.concept_commands import ConceptCommandError

    try:
        return _engine(ctx).ask(ctx.subject or "", _path_id(ctx))
    except ConceptCommandError as exc:
        raise CommandError(str(exc)) from exc


HANDLERS = {name: _concept_command for name in ("isolate", "learn", "explain", "deep", "working")}
HANDLERS.update({"compare": cmd_compare, "ask": cmd_ask})

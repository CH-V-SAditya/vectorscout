"""`foundation <topic> [--all]`, `core <domain>` and `jargon <concept>` (Phase 6)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from vectorscout.commands.context import CommandContext, CommandError
from vectorscout.rendering.model import Output

if TYPE_CHECKING:  # loads on first use, not at start-up
    from vectorscout.storage.repos.concepts import ConceptRow
    from vectorscout.workflows.maps import MapWorkflow

FLAGS = {"foundation": {"--all"}, "core": set(), "jargon": set()}


def _workflow(ctx: CommandContext) -> MapWorkflow:
    from vectorscout.workflows.maps import MapWorkflow

    graphs = ctx.services.graph
    if graphs is None:
        raise CommandError(f"`{ctx.step.name}` needs the database, which is unavailable in this run.")
    return MapWorkflow(graphs, ctx.services.notify)


def _subject_and_flags(ctx: CommandContext) -> tuple[str, set[str]]:
    """The typed topic without its flags (`foundation transformer --all`), and the flags."""
    allowed = FLAGS[ctx.step.name.lower()]
    flags = {t.text.lower() for t in ctx.step.args if not t.quoted and t.text.startswith("--")}
    unknown = flags - allowed
    if unknown:
        hint = f" Use: {', '.join(sorted(allowed))}." if allowed else ""
        raise CommandError(f"Unknown option {', '.join(sorted(unknown))} for `{ctx.step.name}`.{hint}")
    if ctx.item is not None or not ctx.step.args:
        return ctx.subject or "", flags
    words = [t.text for t in ctx.step.args if t.quoted or not t.text.startswith("--")]
    return " ".join(words), flags


def _concept(ctx: CommandContext, workflow: MapWorkflow) -> ConceptRow:
    from vectorscout.workflows.maps import Choice, MapError

    try:
        if ctx.item is not None and ctx.item.concept_id:
            return workflow.concept(ctx.item.concept_id)
        text, _ = _subject_and_flags(ctx)
        found = workflow.resolve(text)
        if isinstance(found, Choice):
            picked = ctx.services.ui.choose(f"'{found.name}' can mean several concepts. Which one?",
                                            list(found.options))
            if picked is None:
                raise CommandError("cancelled by user")
            return workflow.concept(found.options[picked])
        return found
    except MapError as exc:
        raise CommandError(str(exc)) from exc


def cmd_foundation(ctx: CommandContext) -> Output:
    workflow = _workflow(ctx)
    _, flags = _subject_and_flags(ctx)
    return workflow.foundation(_concept(ctx, workflow), all_links="--all" in flags)


def cmd_core(ctx: CommandContext) -> Output:
    workflow = _workflow(ctx)
    _subject_and_flags(ctx)
    return workflow.core(_concept(ctx, workflow))


def cmd_jargon(ctx: CommandContext) -> Output:
    workflow = _workflow(ctx)
    _subject_and_flags(ctx)
    return workflow.jargon(_concept(ctx, workflow))


HANDLERS = {"foundation": cmd_foundation, "core": cmd_core, "jargon": cmd_jargon}

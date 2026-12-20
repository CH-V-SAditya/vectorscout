"""`search "<topic>"` (Phase 2): collect papers into the active path, with a cited summary."""

from __future__ import annotations

from vectorscout.commands.context import CommandContext, CommandError
from vectorscout.guidance.suggestions import quote
from vectorscout.rendering.model import Output


def cmd_search(ctx: CommandContext) -> Output:
    from vectorscout.workflows.search import SearchError  # loads on first use, not at start-up

    workflow = ctx.services.search
    if workflow is None:
        raise CommandError("search needs the database, which is unavailable in this run.")
    try:
        out = workflow.run(ctx.subject or "", ctx.state.path)
    except SearchError as exc:
        raise CommandError(str(exc)) from exc
    topic = out.subject or ""
    if out.sources:
        out.suggestions = [f"foundation {quote(topic)}", "learn > [1]", f"jargon {quote(topic)}"]
    else:
        out.suggestions = [f"search {quote(topic + ' survey')}"]
    return out


HANDLERS = {"search": cmd_search}

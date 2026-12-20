"""Next-step suggestions shown after an output.

Handlers propose follow-ups such as `teach > [1]` or `jargon "RAG"`. Only
suggestions that parse, bind against the registry and name a command that is
already built are shown, so a suggestion never leads to an error.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from vectorscout.syntax import ParseError, parse_line

if TYPE_CHECKING:
    from vectorscout.commands.registry import Registry

MAX_SUGGESTIONS = 3


def is_valid_line(line: str, registry: Registry, *, require_available: bool = True) -> bool:
    from vectorscout.commands.registry import BindError

    try:
        parsed = parse_line(line)
    except ParseError:
        return False
    if parsed.is_empty:
        return False
    for group in parsed.groups:
        for i, step in enumerate(group.steps):
            spec = registry.get(step.name)
            if spec is None or (require_available and not spec.available):
                return False
            try:
                spec.bind(step, chained=i > 0)
            except BindError:
                return False
    return True


def valid_suggestions(suggestions: list[str], registry: Registry) -> list[str]:
    out: list[str] = []
    for line in suggestions:
        if line not in out and is_valid_line(line, registry):
            out.append(line)
        if len(out) == MAX_SUGGESTIONS:
            break
    return out


def quote(text: str) -> str:
    """Quote a subject for use in a suggested command line."""
    return '"' + text.replace('"', "'") + '"'

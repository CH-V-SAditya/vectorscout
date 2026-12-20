"""Tab completion and inline syntax hints for the prompt.

Completes command names (at the start and after > && ;), sub-options such as
`path create`, help topics, and references from the last output. Path,
session and concept names come from providers that later phases plug in.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from prompt_toolkit.completion import CompleteEvent, Completer, Completion
from prompt_toolkit.document import Document

from vectorscout.commands.context import ShellState
from vectorscout.commands.registry import Registry

NameProvider = Callable[[], Iterable[str]]

_HELP_TOPICS = ("combinators", "examples")


def current_segment(text: str) -> str:
    """Text after the last operator (> && ;) that is outside quotes."""
    in_quote = False
    start = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == '"':
            in_quote = not in_quote
        elif not in_quote and ch in ">;":
            start = i + 1
        elif not in_quote and text.startswith("&&", i):
            start = i + 2
            i += 1
        i += 1
    return text[start:]


def syntax_hint(text: str, registry: Registry) -> str | None:
    words = current_segment(text).split()
    if not words:
        return None
    spec = registry.get(words[0].rstrip(":"))
    if spec is None:
        return None
    status = "" if spec.available else f"  (planned, Phase {spec.phase})"
    return f"{spec.syntax} — {spec.summary}{status}"


def _name_kind(command: str, words: list[str], position: int) -> str | None:
    """Which names fit at this position: "path", "session" or None."""
    sub = words[1] if len(words) > 1 else ""
    if command == "switch" and position == 1:
        return "path"
    if command == "path" and position >= 2 and (sub == "restore" or (sub == "merge" and position in (2, 3))):
        return "path"
    if command == "session" and position >= 2:
        if sub in ("open", "delete", "restore") or (sub == "merge" and position in (2, 3)):
            return "session"
        if sub in ("link", "unlink"):
            return "session" if position == 2 else "path" if position == 3 else None
    return None


class VectorScoutCompleter(Completer):
    def __init__(
        self,
        registry: Registry,
        state: ShellState,
        providers: dict[str, NameProvider] | None = None,
    ) -> None:
        self.registry = registry
        self.state = state
        # keys: "path", "session", "concept"; each returns names to offer
        self.providers = providers or {}

    def _names(self, kind: str) -> list[str]:
        provider = self.providers.get(kind)
        return list(provider()) if provider else []

    def candidates(self, text: str) -> list[str]:
        segment = current_segment(text)
        words = segment.split()
        trailing_space = segment.endswith(" ") or not segment
        word = "" if trailing_space else (words[-1] if words else "")
        position = len(words) if trailing_space else len(words) - 1

        if word.startswith("["):
            last = self.state.last_output
            options = (last.addresses + ["[*]"]) if last else []
            return [a for a in options if a.startswith(word)]

        if position == 0:
            return [n for n in self.registry.names if n.startswith(word.lower())]

        spec = self.registry.get(words[0].rstrip(":"))
        if spec is None:
            return []
        if spec.name == "help" and position == 1:
            options = [*self.registry.names, *_HELP_TOPICS]
            return [o for o in options if o.startswith(word.lower())]
        if spec.subcommands and position == 1:
            return [s for s in spec.subcommands if s.startswith(word.lower())]
        kind = _name_kind(spec.name, [w.lower() for w in words], position)
        if kind is not None:
            return [n for n in self._names(kind) if n.lower().startswith(word.lower())]
        return [n for n in self._names("concept") if n.lower().startswith(word.lower().strip('"'))]

    def get_completions(self, document: Document, complete_event: CompleteEvent):
        text = document.text_before_cursor
        segment = current_segment(text)
        word = "" if (segment.endswith(" ") or not segment) else segment.split()[-1]
        for option in self.candidates(text):
            yield Completion(option, start_position=-len(word))

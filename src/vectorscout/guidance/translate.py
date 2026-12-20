"""Plain English → a command line with one small-model call, when no free pattern matches (PLAN.md §3.10).

The translation is only ever *proposed*: the shell shows it and runs it after the user confirms. A reply
that does not parse, names an unknown or unbuilt command, or does not bind is rejected, and the user sees
help instead. Translations are remembered, so the same request never costs twice.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from vectorscout.guidance.suggestions import is_valid_line
from vectorscout.storage.repos import cache as cache_repo

if TYPE_CHECKING:
    import sqlite3

    from vectorscout.ai.client import AIClient
    from vectorscout.commands.registry import Registry

MAX_CHARS = 300


def normalize_request(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower()).rstrip("?.! ")


class Translator:
    def __init__(self, ai: AIClient | None, conn: sqlite3.Connection, registry: Registry) -> None:
        self.ai = ai
        self.conn = conn
        self.registry = registry
        self.problem: str | None = None  # why the last request was not translated (no key, AI error)

    def translate(self, text: str) -> str | None:
        """A valid command line for the request, or None."""
        from vectorscout.ai.answers import Translation
        from vectorscout.ai.client import AIError, AIUnavailable
        from vectorscout.ai.templates import template_for

        self.problem = None
        key = normalize_request(text)
        if not key or len(text) > MAX_CHARS:
            return None
        stored = cache_repo.translation(self.conn, key)
        if stored is not None and is_valid_line(stored[0], self.registry):
            return stored[0]
        if self.ai is None:
            return None

        def check(answer: Translation) -> list[str]:
            if answer.possible and not is_valid_line(answer.command_line, self.registry):
                return [f"`{answer.command_line}` is not a valid command line; use only the listed commands "
                        "and their syntax"]
            return []

        try:
            result = self.ai.ask(template_for("translate"), Translation, [], self._task(text), check=check,
                                 retries=0)
        except AIUnavailable as exc:
            self.problem = str(exc)
            return None
        except AIError as exc:
            self.problem = f"Could not work out a command ({exc})."
            return None
        answer = result.answer
        if not answer.possible or not is_valid_line(answer.command_line, self.registry):
            return None
        cache_repo.save_translation(self.conn, key, answer.command_line, "ai")
        return answer.command_line

    def accepted(self, text: str) -> None:
        cache_repo.accept_translation(self.conn, normalize_request(text))

    def _task(self, text: str) -> str:
        lines = ["Commands (syntax — what it does):"]
        for spec in self.registry:
            if spec.available and spec.name not in ("exit", "help"):
                lines.append(f"- {spec.syntax.split('   ')[0]} — {spec.summary}")
        lines += ["", f"Request: {text.strip()}"]
        return "\n".join(lines)

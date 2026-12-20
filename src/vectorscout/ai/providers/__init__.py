"""Provider backends: the only code that talks to a model API (docs/API_FLOW.md §3.4).

`AIClient` owns the contract (prompts, schema check, one retry, usage log) and
hands each request to a backend as plain values; the backend returns a
provider-neutral `Reply`. Adding a provider (e.g. Ollama, FUTURE_SCOPE.md)
means adding one module here.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from vectorscout.config import Settings

Stop = Literal["end", "max_tokens", "refusal"]


@dataclass
class Reply:
    text: str
    stop: Stop
    model: str
    input_tokens: int = 0  # uncached input, billed at the full rate
    output_tokens: int = 0  # includes thinking tokens
    cache_read_tokens: int = 0


class Backend(Protocol):
    name: str  # shown in messages: "Gemini", "Claude"

    def available(self) -> bool:
        """Cheap check (no SDK import) that credentials may exist."""

    def connect(self) -> None:
        """Import the SDK and build the client; may take a moment. Raises AIUnavailable."""

    def generate(self, *, model: str, tier: str, system: str, user: str, schema: dict[str, Any]) -> Reply:
        """One request. Raises AIUnavailable (credentials) or AIError (anything else)."""

    def missing_key_message(self, rejected: bool = False) -> str: ...


def make_backend(settings: Settings, create: Callable[..., Any] | None = None) -> Backend:
    """The backend for `settings.ai_provider`; `create` replaces the SDK call in tests."""
    if settings.ai_provider == "claude":
        from vectorscout.ai.providers.claude import ClaudeBackend

        return ClaudeBackend(settings, create)
    from vectorscout.ai.providers.gemini import GeminiBackend

    return GeminiBackend(settings, create)

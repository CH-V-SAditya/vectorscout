"""Claude backend (Anthropic SDK).

- Structured output via `output_config.format` (JSON schema); effort per tier.
- The system block carries a cache breakpoint (prompt caching).
- Models that support it opt into server-side refusal fallbacks.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from vectorscout.ai.errors import AIError, AIUnavailable
from vectorscout.ai.providers import Reply
from vectorscout.config import Settings

EFFORT = {"small": "low", "mid": "medium"}
MAX_TOKENS = {"small": 4000, "mid": 12000}  # caps include thinking; billing is for tokens actually used
FALLBACK_BETA = "server-side-fallback-2026-07-01"


def credentials_possible(settings: Settings, env: dict[str, str] | None = None) -> bool:
    """Cheap check before importing the SDK (its import alone takes seconds).

    True when a key or token is set, a login profile is selected, or the SDK's
    config folder (where `ant auth login` stores profiles) exists.
    """
    env = dict(os.environ) if env is None else env
    if settings.anthropic_api_key or env.get("ANTHROPIC_API_KEY") or env.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    if env.get("ANTHROPIC_PROFILE") or env.get("ANTHROPIC_FEDERATION_RULE_ID"):
        return True
    folders = [env.get("ANTHROPIC_CONFIG_DIR"), Path.home() / ".config" / "anthropic"]
    if env.get("APPDATA"):
        folders.append(Path(env["APPDATA"]) / "Anthropic")
    return any(f and Path(f).exists() for f in folders)


def _uses_fallbacks(model: str) -> bool:
    return model.startswith(("claude-sonnet-5-5", "claude-opus-5", "claude-fable-5"))


class ClaudeBackend:
    name = "Claude"

    def __init__(self, settings: Settings, create: Callable[..., Any] | None = None) -> None:
        self.settings = settings
        self._create = create
        self._client = None
        self._lock = threading.Lock()

    def available(self) -> bool:
        return self._create is not None or self._client is not None or credentials_possible(self.settings)

    def connect(self) -> None:
        if self._create is not None:
            return
        import anthropic

        with self._lock:
            if self._client is None:
                try:
                    key = self.settings.anthropic_api_key
                    self._client = (anthropic.Anthropic(api_key=key, max_retries=2) if key
                                    else anthropic.Anthropic(max_retries=2))
                except anthropic.AnthropicError as exc:
                    raise AIUnavailable(self.missing_key_message()) from exc

    def request(self, *, model: str, tier: str, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        request: dict[str, Any] = {
            "model": model,
            "max_tokens": MAX_TOKENS[tier],
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "output_config": {"format": {"type": "json_schema", "schema": schema}, "effort": EFFORT[tier]},
            "messages": [{"role": "user", "content": user}],
        }
        if _uses_fallbacks(model):
            request["fallbacks"] = "default"
        return request

    def generate(self, *, model: str, tier: str, system: str, user: str, schema: dict[str, Any]) -> Reply:
        request = self.request(model=model, tier=tier, system=system, user=user, schema=schema)
        message = self._create(**request) if self._create is not None else self._send(request)
        return to_reply(message, model)

    def _send(self, request: dict[str, Any]) -> Any:
        import anthropic

        self.connect()
        try:
            if "fallbacks" in request:
                return self._client.beta.messages.create(betas=[FALLBACK_BETA], **request)
            return self._client.messages.create(**request)
        except anthropic.AuthenticationError as exc:
            raise AIUnavailable(self.missing_key_message(rejected=True)) from exc
        except TypeError as exc:  # the SDK's "Could not resolve authentication method"
            if "authentication" not in str(exc).lower():
                raise
            raise AIUnavailable(self.missing_key_message()) from exc
        except anthropic.RateLimitError as exc:
            raise AIError("The Claude API is rate-limiting this key; try again in a minute.") from exc
        except anthropic.BadRequestError as exc:
            raise AIError(f"The Claude API rejected the request: {exc.message}") from exc
        except anthropic.APIStatusError as exc:
            raise AIError(f"The Claude API returned an error ({exc.status_code}); try again shortly.") from exc
        except anthropic.APIConnectionError as exc:
            raise AIError("Could not reach the Claude API (network problem).") from exc
        except anthropic.AnthropicError as exc:  # e.g. CredentialsError from a missing login profile
            raise AIUnavailable(f"{self.missing_key_message()} ({exc})") from exc

    def missing_key_message(self, rejected: bool = False) -> str:
        first = "The Claude API key was rejected." if rejected else "No Claude API credentials found."
        return (f"{first} Run `ant auth login`, or set ANTHROPIC_API_KEY in a .env file "
                "(in this folder or the VectorScout home folder). Free commands keep working.")


def to_reply(message: Any, model: str) -> Reply:
    stop_reason = getattr(message, "stop_reason", None)
    stop = "refusal" if stop_reason == "refusal" else "max_tokens" if stop_reason == "max_tokens" else "end"
    text = "".join(getattr(b, "text", "") for b in message.content if getattr(b, "type", "") == "text")
    usage = getattr(message, "usage", None)
    return Reply(
        text=text, stop=stop, model=getattr(message, "model", model) or model,
        input_tokens=(getattr(usage, "input_tokens", 0) or 0) + (getattr(usage, "cache_creation_input_tokens", 0) or 0),
        output_tokens=getattr(usage, "output_tokens", 0) or 0,
        cache_read_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
    )

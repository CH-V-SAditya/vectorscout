"""Gemini backend (google-genai SDK, Gemini Developer API with an API key).

- Structured output: `response_mime_type="application/json"` plus the answer's
  JSON schema (`response_json_schema`).
- Thinking is kept small for cost: `minimal` on the small tier, `low` on the
  mid tier (Gemini 3+); Gemini 2.5 uses token budgets instead.
- The system instruction is the same text for every call of a command, so
  Gemini's implicit prefix caching can reuse it; cached tokens are logged.
- 5xx answers are retried once by the SDK; a 429 is reported at once.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from vectorscout.ai.errors import AIError, AIUnavailable
from vectorscout.ai.providers import Reply
from vectorscout.config import Settings

MAX_TOKENS = {"small": 4000, "mid": 12000}  # includes thinking tokens
TIMEOUT_MS = 60_000
REFUSALS = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "LANGUAGE",
            "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT"}


def thinking_for(model: str, tier: str) -> dict[str, Any] | None:
    """Smallest useful thinking per model family; None leaves the model's default."""
    if model.startswith(("gemini-3", "gemini-4")):
        # Flash models accept "minimal"; others may not, so they get "low".
        return {"thinking_level": "minimal" if tier == "small" and "flash" in model else "low"}
    if model.startswith("gemini-2.5"):
        if tier == "small":
            return {"thinking_budget": 128 if "pro" in model else 0}  # Pro cannot turn thinking off
        return {"thinking_budget": 1024}
    return None


def _name(value: Any) -> str:
    return str(getattr(value, "value", value) or "")


class GeminiBackend:
    name = "Gemini"

    def __init__(self, settings: Settings, create: Callable[..., Any] | None = None) -> None:
        self.settings = settings
        self._create = create
        self._client = None
        self._lock = threading.Lock()

    def available(self) -> bool:
        return self._create is not None or self._client is not None or bool(self.settings.gemini_api_key)

    def connect(self) -> None:
        if self._create is not None:
            return
        if not self.settings.gemini_api_key:
            raise AIUnavailable(self.missing_key_message())
        from google import genai
        from google.genai import types

        with self._lock:
            if self._client is None:
                options = types.HttpOptions(
                    timeout=TIMEOUT_MS,
                    retry_options=types.HttpRetryOptions(attempts=2, http_status_codes=[500, 502, 503, 504]),
                )
                self._client = genai.Client(api_key=self.settings.gemini_api_key, http_options=options)

    def request(self, *, model: str, tier: str, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        config: dict[str, Any] = {
            "system_instruction": system,
            "response_mime_type": "application/json",
            "response_json_schema": schema,
            "max_output_tokens": MAX_TOKENS[tier],
        }
        thinking = thinking_for(model, tier)
        if thinking is not None:
            config["thinking_config"] = thinking
        return {"model": model, "contents": user, "config": config}

    def generate(self, *, model: str, tier: str, system: str, user: str, schema: dict[str, Any]) -> Reply:
        request = self.request(model=model, tier=tier, system=system, user=user, schema=schema)
        response = self._create(**request) if self._create is not None else self._send(request)
        return to_reply(response, model)

    def _send(self, request: dict[str, Any]) -> Any:
        import httpx
        from google.genai import errors

        self.connect()
        try:
            return self._client.models.generate_content(**request)
        except errors.APIError as exc:
            raise self._map_error(exc, request["model"]) from exc
        except httpx.TransportError as exc:
            raise AIError("Could not reach the Gemini API (network problem).") from exc

    def _map_error(self, exc: Any, model: str) -> Exception:
        code = getattr(exc, "code", None) or 0
        status = _name(getattr(exc, "status", ""))
        text = str(getattr(exc, "message", "") or "")
        if code in (401, 403) or "API key" in text or status in ("UNAUTHENTICATED", "PERMISSION_DENIED"):
            return AIUnavailable(self.missing_key_message(rejected=True))
        if code == 429:
            return AIError("The Gemini API is rate-limiting this key (free-tier limits are per minute and per "
                           "day); try again shortly.", detail=text)
        if code == 404:
            hint = next((s.strip() for s in text.split(".") if "use models/" in s), "")
            hint = f" Google suggests: {hint.replace('models/', '')}." if hint else ""
            return AIError(f"The Gemini model {model!r} is not available to this key.{hint} Set "
                           "VECTORSCOUT_MODEL_SMALL / VECTORSCOUT_MODEL_MID in .env to an available model.",
                           detail=text)
        if 400 <= code < 500:
            return AIError(f"The Gemini API rejected the request: {text or status}", detail=text)
        return AIError(f"The Gemini API returned an error ({code}); try again shortly.", detail=text)

    def missing_key_message(self, rejected: bool = False) -> str:
        first = "The Gemini API key was rejected." if rejected else "No Gemini API key found."
        return (f"{first} Set GEMINI_API_KEY in a .env file (in this folder or the VectorScout home folder); "
                "keys come from Google AI Studio. Free commands keep working.")


def to_reply(response: Any, model: str) -> Reply:
    candidates = getattr(response, "candidates", None) or []
    first = candidates[0] if candidates else None
    finish = _name(getattr(first, "finish_reason", None)) if first is not None else ""
    blocked = _name(getattr(getattr(response, "prompt_feedback", None), "block_reason", None))
    if (first is None and blocked) or finish in REFUSALS:
        stop = "refusal"
    elif finish == "MAX_TOKENS":
        stop = "max_tokens"
    else:
        stop = "end"  # STOP, or OTHER / MALFORMED_RESPONSE: the parse check decides
    parts = getattr(getattr(first, "content", None), "parts", None) or []
    text = "".join(getattr(p, "text", None) or "" for p in parts if not getattr(p, "thought", False))
    usage = getattr(response, "usage_metadata", None)
    prompt = getattr(usage, "prompt_token_count", 0) or 0
    cached = getattr(usage, "cached_content_token_count", 0) or 0
    return Reply(
        text=text, stop=stop, model=getattr(response, "model_version", None) or model,
        input_tokens=max(prompt - cached, 0),
        output_tokens=(getattr(usage, "candidates_token_count", 0) or 0)
        + (getattr(usage, "thoughts_token_count", 0) or 0),
        cache_read_tokens=cached,
    )

"""AIClient: the AI-call contract, independent of the provider (docs/API_FLOW.md §3.4, §4).

- The provider (Gemini by default, or Claude) is a setting; its backend in
  `ai/providers/` is the only code that calls a model API.
- Model per tier from config: a small, cheap model for short outputs, a
  mid-tier model for teaching and explanations.
- The answer schema is sent as structured output; the reply is validated with
  pydantic and the command's own check (for example: every sentence cited). A
  rejected reply is asked for again once, with the reason; a second rejection
  fails the step.
- Every call is written to the usage log (tokens, cache reads, latency).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from vectorscout.ai import prompts
from vectorscout.ai.errors import AIError, AIUnavailable
from vectorscout.ai.providers import Backend, Reply, make_backend
from vectorscout.ai.schemas import AnswerSchema, ReplyError, parse_reply
from vectorscout.ai.templates import StyleTemplate
from vectorscout.config import Settings
from vectorscout.knowledge.retrieval import Evidence
from vectorscout.rendering.citations import split_grouped

__all__ = ["AIClient", "AIError", "AIResult", "AIUnavailable", "json_schema"]


@dataclass
class AIResult[T: AnswerSchema]:
    answer: T
    sources: list[prompts.NumberedEvidence]
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    latency_ms: int = 0
    attempts: int = 1


Check = Callable[[Any], list[str]]  # returns problems; empty means the answer is acceptable
UsageSink = Callable[..., None]


def json_schema(schema: type[AnswerSchema]) -> dict[str, Any]:
    data = schema.model_json_schema()
    data.pop("title", None)
    for prop in data.get("properties", {}).values():
        prop.pop("title", None)
    return data


class AIClient:
    def __init__(self, settings: Settings, *, backend: Backend | None = None,
                 create: Callable[..., Any] | None = None, usage: UsageSink | None = None) -> None:
        """`create` replaces the provider SDK's call in tests (it receives the provider's own request)."""
        self.settings = settings
        self.backend = backend or make_backend(settings, create)
        self.usage = usage
        self._warming: threading.Thread | None = None

    @property
    def provider(self) -> str:
        return self.backend.name

    def warm_up(self) -> None:
        """Import the SDK and build the client in the background, so it overlaps with
        fetching instead of adding to it. Does nothing without credentials."""
        if self._warming is not None or not self.backend.available():
            return

        def build() -> None:
            with suppress(Exception):  # errors surface on the real call
                self.backend.connect()

        self._warming = threading.Thread(target=build, name="ai-warm-up", daemon=True)
        self._warming.start()

    def _generate(self, **kwargs: Any) -> Reply:
        if not self.backend.available():
            raise AIUnavailable(self.backend.missing_key_message())
        if self._warming is not None:
            self._warming.join()
        return self.backend.generate(**kwargs)

    # -- the contract -------------------------------------------------------------

    def model_for(self, template: StyleTemplate) -> str:
        return self.settings.small_model if template.tier == "small" else self.settings.mid_model

    def ask[T: AnswerSchema](self, template: StyleTemplate, schema: type[T], evidence: Sequence[Evidence],
                             task: str, *, check: Check | None = None, retries: int = 1) -> AIResult[T]:
        numbered = prompts.number_evidence(evidence)
        model = self.model_for(template)
        system = prompts.system_text(template)
        answer_schema = json_schema(schema)

        totals = {"input": 0, "output": 0, "cache": 0}
        started = time.perf_counter()
        feedback: str | None = None
        for attempt in range(1, retries + 2):
            t0 = time.perf_counter()
            reply = self._generate(model=model, tier=template.tier, system=system,
                                   user=prompts.user_text(task, numbered, feedback), schema=answer_schema)
            try:
                answer = self._answer(reply, schema, check)
            except ReplyError as exc:
                self._count(reply, totals, template.command, "rejected", t0)
                feedback = str(exc)
                continue
            except AIError:
                self._count(reply, totals, template.command, "failed", t0)
                raise
            self._count(reply, totals, template.command, "ok", t0)
            return AIResult(answer, numbered, reply.model, totals["input"], totals["output"], totals["cache"],
                            int((time.perf_counter() - started) * 1000), attempt)
        raise AIError("The model's answer broke the answer rules twice (for example an uncited claim); "
                      "nothing was shown.", detail=feedback)

    def _answer[T: AnswerSchema](self, reply: Reply, schema: type[T], check: Check | None) -> T:
        if reply.stop == "refusal":
            raise AIError("The model declined to answer this request.")
        if reply.stop == "max_tokens":
            raise ReplyError("the answer was cut off at the length limit; write a shorter answer")
        answer = parse_reply(schema, split_grouped(reply.text))
        problems = check(answer) if check else []
        if problems:
            raise ReplyError("; ".join(problems))
        return answer

    def _count(self, reply: Reply, totals: dict[str, int], command: str, status: str, t0: float) -> None:
        totals["input"] += reply.input_tokens
        totals["output"] += reply.output_tokens
        totals["cache"] += reply.cache_read_tokens
        if self.usage is not None:
            with suppress(Exception):  # logging must never break a command
                self.usage(command=f"{command}:ai", status=status, latency_ms=int((time.perf_counter() - t0) * 1000),
                           model=reply.model, input_tokens=reply.input_tokens, output_tokens=reply.output_tokens,
                           cache_read_tokens=reply.cache_read_tokens)

"""Answer schemas: the structured JSON each AI-backed command must return.

Per-command schemas live in `ai/answers.py` (added phase by phase). This
module holds the base class and the parse-with-one-retry rule from
docs/API_FLOW.md §4.1.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable

from pydantic import BaseModel, ConfigDict, ValidationError

_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL)


class AnswerSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ReplyError(ValueError):
    """The model's reply could not be turned into a valid answer."""


def parse_reply[T: AnswerSchema](schema: type[T], text: str) -> T:
    """Parse JSON text (optionally inside a ``` fence) into the schema."""
    m = _FENCE_RE.match(text)
    raw = m.group(1) if m else text
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ReplyError(f"Reply is not valid JSON: {exc.msg}") from exc
    try:
        return schema.model_validate(data)
    except ValidationError as exc:
        raise ReplyError(f"Reply does not match {schema.__name__}: {exc.error_count()} problem(s)") from exc


def parse_with_retry[T: AnswerSchema](
    schema: type[T], ask: Callable[[str | None], str], retries: int = 1
) -> T:
    """Call `ask(None)`; if the reply is invalid, call `ask(feedback)` up to `retries` times.

    `feedback` describes what was wrong so the model can correct it.
    """
    feedback: str | None = None
    last: ReplyError | None = None
    for _attempt in range(retries + 1):
        reply = ask(feedback)
        try:
            return parse_reply(schema, reply)
        except ReplyError as exc:
            feedback = f"{exc}. Reply again with JSON that matches the schema exactly."
            last = exc
    raise ReplyError(f"Invalid reply after {retries + 1} attempts: {last}")

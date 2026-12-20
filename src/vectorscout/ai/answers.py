"""Per-command answer schemas (grows phase by phase).

Each schema is sent to the API as a JSON schema (structured outputs), so the
reply always parses; pydantic validates it again on our side, and each
command adds its own content checks (for example: every sentence cited).
"""

from __future__ import annotations

from pydantic import Field

from vectorscout.ai.schemas import AnswerSchema


class SearchSummary(AnswerSchema):
    """`search`: one short cited paragraph about what the retrieved sources say."""

    summary: str = Field(description=(
        "One paragraph of 3 to 5 sentences on what the evidence says about the topic. Every sentence carries "
        "at least one citation marker such as [S1] or [S2][S5], placed before the sentence's final period."
    ))
    gaps: str = Field(description=(
        "One sentence naming an important part of the topic the evidence does not cover, without citations; "
        "an empty string if the evidence covers the topic well."
    ))


class SenseChoice(AnswerSchema):
    item: int = Field(description="The item number from the task.")
    concept: str = Field(description="The chosen option's ID exactly as listed, or \"none\" if no option fits.")


class SenseChoices(AnswerSchema):
    """Concept linking close calls: which meaning a name has in its passage (batched, small tier)."""

    choices: list[SenseChoice] = Field(description="One choice per item, in item order.")

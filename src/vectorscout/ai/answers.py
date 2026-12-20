"""Per-command answer schemas (grows phase by phase).

Each schema is sent to the API as a JSON schema (structured outputs), so the
reply always parses; pydantic validates it again on our side, and each
command adds its own content checks (for example: every sentence cited).
"""

from __future__ import annotations

from typing import Literal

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
    """Concept linking close calls: which meaning a name has in its passage (batched, mid tier)."""

    choices: list[SenseChoice] = Field(description="One choice per item, in item order.")


class PrereqVerdict(AnswerSchema):
    item: int = Field(description="The item number from the task.")
    first: Literal["A", "B", "neither"] = Field(description=(
        "\"A\" if A must be understood before B, \"B\" if B must be understood before A, \"neither\" if a learner "
        "can understand either without the other."))


class PrereqVerdicts(AnswerSchema):
    """Uncertain prerequisite links: which concept a learner needs first (batched, mid tier)."""

    verdicts: list[PrereqVerdict] = Field(description="One verdict per item, in item order.")


CATEGORIES = ("Models", "Research", "Tools", "Industry", "Infrastructure")


class StoryCard(AnswerSchema):
    story: str = Field(description="The story's evidence ID exactly as given, such as S3.")
    headline: str = Field(description="One plain line, at most 14 words, saying what happened.")
    why_it_matters: str = Field(description=(
        "One or two sentences on the technical or industry impact, using only the story's own text; no hype."))
    details: list[str] = Field(description=(
        "Up to 5 short concrete facts from the story's text (numbers, names, what changed); fewer if the text "
        "has fewer."))
    category: Literal["Models", "Research", "Tools", "Industry", "Infrastructure"]
    relevance: Literal["Low", "Medium", "High"] = Field(description=(
        "How much an AI engineer should care: High for major releases or results, Low for minor or "
        "promotional items."))


class StoryCards(AnswerSchema):
    """`scan` and `focus`: one card per story given (cached per story, so each is paid for once)."""

    cards: list[StoryCard] = Field(description="Exactly one card per story, in the order given.")

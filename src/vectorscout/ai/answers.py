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


MAX_LINKS = 8


class Foundation(AnswerSchema):
    name: str = Field(description="The concept's usual name, as a Wikipedia article title would give it.")
    why: str = Field(description="At most 10 words: what the learner needs it for.")


class Related(AnswerSchema):
    name: str = Field(description="The concept's usual name, as a Wikipedia article title would give it.")
    relation: Literal["part of", "variant of", "used with", "alternative to", "applied in"] = Field(description=(
        "How it relates to the concept: it is part of it, a variant of it, used with it, an alternative to it, "
        "or a field it is applied in."))
    why: str = Field(description="At most 10 words.")


class ConceptLinks(AnswerSchema):
    item: int = Field(description="The item number from the task.")
    known: bool = Field(description=(
        "false if you do not recognise this concept or know it only vaguely; then both lists are empty."))
    foundations: list[Foundation] = Field(description=(
        "Up to 8 concepts a learner must understand before this one: direct foundations only, most important "
        "first; not broad fields it belongs to."))
    related: list[Related] = Field(description="Up to 8 closely related concepts that are not foundations.")


class ConceptLinksBatch(AnswerSchema):
    """Phase 5b proposals: foundations and related concepts per concept (batched, mid tier)."""

    concepts: list[ConceptLinks] = Field(description="One entry per item, in item order.")


class SourcedFoundation(Foundation):
    sources: list[str] = Field(description="Evidence IDs that support it, such as [\"S1\"]; at least one.")


class SourcedRelated(Related):
    sources: list[str] = Field(description="Evidence IDs that support it, such as [\"S2\"]; at least one.")


class SourcedLinks(AnswerSchema):
    """Phase 5b research for a concept the model does not know: the same lists, each item cited."""

    foundations: list[SourcedFoundation] = Field(description=(
        "Up to 8 concepts a learner must understand before this one, as the evidence shows; most important "
        "first."))
    related: list[SourcedRelated] = Field(description="Up to 8 closely related concepts the evidence names.")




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


# -- Phase 7: concept commands ----------------------------------------------------------------------

CITED = "Every sentence carries at least one citation marker such as [S1], placed before its final period."


class IsolateAnswer(AnswerSchema):
    """`isolate`: the core idea of one concept, nothing else."""

    idea: str = Field(description=f"The core idea in 3 to 5 plain sentences, about this concept only. {CITED}")
    examples: list[str] = Field(description=(
        "One or two short concrete examples (one sentence each) that illustrate the idea; markers optional."))


class ExplainAnswer(AnswerSchema):
    """`explain`: very simple terms and an everyday analogy."""

    explanation: str = Field(description=f"2 to 4 very simple sentences, no jargon. {CITED}")
    analogy: str = Field(description="One everyday analogy in one or two sentences; no citation needed.")


class LearnAnswer(AnswerSchema):
    """`learn`: four beginner sections in order."""

    what_it_is: str = Field(description=f"What it is, 2 to 3 sentences. {CITED}")
    how_it_works: str = Field(description=f"How it works, 3 to 5 sentences, intuitive. {CITED}")
    example: str = Field(description=(
        "One concrete example, 2 to 3 sentences; cite the evidence where it states facts."))
    where_used: str = Field(description=f"Where it is used, 2 to 3 sentences. {CITED}")


class SubIdea(AnswerSchema):
    name: str = Field(description="A short name for the sub-idea, 2 to 6 words.")
    text: str = Field(description="1 to 3 sentences explaining it, with at least one citation marker.")


class DeepLevel(AnswerSchema):
    stage: Literal["simple", "intermediate", "advanced"]
    ideas: list[SubIdea] = Field(description="2 to 4 sub-ideas at this stage, each building on the ones before.")


class DeepAnswer(AnswerSchema):
    """`deep`: simple → intermediate → advanced, numbered sub-ideas."""

    levels: list[DeepLevel] = Field(description="Exactly three levels in order: simple, intermediate, advanced.")


class WorkingAnswer(AnswerSchema):
    """`working`: exactly six chronological steps."""

    steps: list[str] = Field(description=(
        "Exactly six steps in order (start, next action, processing, decision, execution, result); one or two "
        "lines each, each with at least one citation marker."))


class CompareRow(AnswerSchema):
    aspect: str = Field(description="What is compared, 1 to 4 words.")
    a: str = Field(description="The first concept on this aspect, one short sentence.")
    b: str = Field(description="The second concept on this aspect, one short sentence.")


class CompareAnswer(AnswerSchema):
    """`compare`: rows of differences, A against B."""

    rows: list[CompareRow] = Field(description=(
        "4 to 7 rows of real differences; each row cites the evidence in a or b (at least one marker per row)."))
    summary: str = Field(description=f"One or two sentences: when to use which. {CITED}")


class AskAnswer(AnswerSchema):
    """`ask`: a direct answer first, then its support."""

    answer: str = Field(description=f"The direct answer in 1 to 3 sentences. {CITED}")
    details: list[str] = Field(description=(
        "0 to 4 supporting points, one or two sentences each, each with at least one citation marker."))
    covered: bool = Field(description="False if the evidence does not answer the question; then say so in answer.")


class SearchPlan(AnswerSchema):
    """A long `whatif` idea → short keyword searches for paper search engines (Phase 10)."""

    queries: list[str] = Field(description=(
        "2 or 3 short searches (2 to 6 words each, plain keywords, no quotes or operators), each naming the "
        "idea's main technique together with what it is combined with or applied to; most specific first."))


class Translation(AnswerSchema):
    """Plain English → one VectorScout command line (Phase 7 guidance)."""

    possible: bool = Field(description="False when no listed command fits the request.")
    command_line: str = Field(description=(
        "One command line using only the listed commands and their syntax, e.g. learn \"attention\"; "
        "subjects in double quotes; chains with > or && only when the request asks for two things. "
        "Empty when possible is false."))


class TeachIntro(AnswerSchema):
    """Lesson 1 of `teach`: what the concept is and a picture of how it works (Phase 8)."""

    definition: str = Field(description=f"A simple definition in 1 to 2 sentences, for a beginner. {CITED}")
    picture: str = Field(description=(
        f"One paragraph (3 to 5 sentences) giving an intuitive picture of how it works, before any detail. {CITED}"))


class TeachLesson(AnswerSchema):
    """One foundation lesson of `teach`, tied to the main concept (Phase 8)."""

    lesson: str = Field(description=(
        f"The foundation taught in 4 to 6 plain sentences, one idea, building on the lessons already taught. "
        f"{CITED}"))
    connection: str = Field(description=(
        "One or two sentences starting 'This is the part of <main concept> that…' or similar, saying how this "
        "foundation is used in the main concept."))
    example: str = Field(description="One short concrete example; citation markers optional.")


class TeachPart(AnswerSchema):
    name: str = Field(description="A short name for this part of the main concept, 2 to 6 words.")
    text: str = Field(description="2 to 4 sentences explaining this part, with at least one citation marker.")
    builds_on: list[str] = Field(description=(
        "Names of the foundations (exactly as listed in the task) this part relies on; empty if none."))


class TeachMain(AnswerSchema):
    """The final lesson of `teach`: the main concept, naming the foundation each part relies on (Phase 8)."""

    overview: str = Field(description=f"2 to 3 sentences putting the foundations together. {CITED}")
    parts: list[TeachPart] = Field(description="3 to 5 parts of the main concept, in a sensible teaching order.")


# -- Phase 10: research commands ----------------------------------------------------------------------


class ExpandSection(AnswerSchema):
    heading: str = Field(description="A short heading for this aspect of the concept, 2 to 6 words.")
    text: str = Field(description=(
        f"2 to 5 sentences combining what several sources say about this aspect. {CITED}"))


class ExpandAnswer(AnswerSchema):
    """`expand`: one explanation that combines every source, never a list of articles."""

    overview: str = Field(description=f"2 to 3 sentences saying what the concept is and why it matters. {CITED}")
    sections: list[ExpandSection] = Field(description=(
        "3 to 5 aspects (for example how it works, variants, results, limits, where it is used), each drawing "
        "on several sources."))
    open_questions: str = Field(description=(
        "One sentence on what the sources disagree on or leave open, with citation markers; an empty string if "
        "nothing is open."))


class Milestone(AnswerSchema):
    concept: str = Field(description="The idea, method or model, by its usual name (a Wikipedia title if any).")
    period: str = Field(description=(
        "When it appeared, as a year (\"1997\") or a span (\"2013–2015\"), taken from the dates of the evidence "
        "it cites."))
    why_it_mattered: str = Field(description=f"1 to 2 sentences on what it made possible. {CITED}")
    what_came_next: str = Field(description=f"One sentence on what built on it or replaced it. {CITED}")


class ArchiveAnswer(AnswerSchema):
    """`archive`: how a field got here, as dated milestones in time order."""

    milestones: list[Milestone] = Field(description="4 to 8 milestones, oldest first.")
    summary: str = Field(description=f"1 to 2 sentences on how the field got to where it is. {CITED}")


WHATIF_STATUSES = ("already exists", "exists partially", "new combination", "possibly novel")


class RelatedWork(AnswerSchema):
    source: str = Field(description="The related work's evidence ID exactly as given, such as S3.")
    relation: str = Field(description=(
        "One or two sentences: what it does that overlaps the idea, and what it lacks; cite it with its ID."))


class WhatIfAnswer(AnswerSchema):
    """`whatif`: is the idea already done? Related work and a cautious status."""

    idea: str = Field(description="The idea restated precisely in one or two sentences; no citations.")
    related: list[RelatedWork] = Field(description=(
        "The 2 to 6 sources closest to the idea, closest first; empty only if none is related."))
    status: Literal["already exists", "exists partially", "new combination", "possibly novel"] = Field(
        description=("already exists: a source does the idea; exists partially: sources do a large part of it; "
                     "new combination: its parts exist separately but no source combines them; possibly novel: "
                     "no source covers its core."))
    why: str = Field(description=f"2 to 4 sentences explaining the status from the sources. {CITED}")
    whats_new: str = Field(description=(
        "1 to 3 sentences on what the idea adds beyond the sources; an empty string if it already exists."))
    conclusion: str = Field(description=(
        "One cautious sentence; novelty is relative to the sources searched, never absolute."))


class Trend(AnswerSchema):
    cluster: int = Field(description="The cluster number from the task.")
    name: str = Field(description="A short name for the trend, 2 to 6 words.")
    change: str = Field(description=(
        "2 to 3 sentences on what is changing and in which direction, citing only this cluster's stories. "
        f"{CITED}"))
    signals: list[str] = Field(description=(
        "Up to 3 concrete facts from this cluster's stories (names, numbers, releases), each with a citation "
        "marker."))


class WeekAnswer(AnswerSchema):
    """`scan week`: what is changing, one entry per cluster of the week's stories."""

    trends: list[Trend] = Field(description="Exactly one entry per cluster, in the order given.")
    overview: str = Field(description=f"One or two sentences on the week as a whole. {CITED}")

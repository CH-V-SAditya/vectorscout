"""Style templates: how each AI-backed command should sound and how long it may be.

A template is part of the cached system prompt for its command (see
docs/API_FLOW.md §4.1). `max_output_tokens` is both a length limit and a cost
limit. Bump `version` whenever a template changes, so cached outputs made
with the old wording are refreshed (output_cache.template_version).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Tier = Literal["small", "mid"]

COMMON_RULES = (
    "Use only the numbered evidence provided; never rely on memory alone.",
    "Cite every factual sentence with markers like [S1] that match the evidence IDs.",
    "If the evidence does not cover something, say so instead of guessing.",
    "Return JSON that matches the schema exactly.",
)


@dataclass(frozen=True)
class StyleTemplate:
    command: str
    tier: Tier
    tone: str
    reading_level: str
    max_output_tokens: int
    rules: tuple[str, ...]
    version: int = 1
    evidence_rules: bool = True  # False: the answer comes from the model's own knowledge (no evidence given)

    def system_text(self) -> str:
        common = COMMON_RULES if self.evidence_rules else COMMON_RULES[-1:]
        lines = [
            f"You are VectorScout's `{self.command}` writer.",
            f"Tone: {self.tone}. Reading level: {self.reading_level}.",
            "Rules:",
            *(f"- {r}" for r in (*common, *self.rules)),
        ]
        return "\n".join(lines)


_TEMPLATES = [
    StyleTemplate("scan", "small", "neutral, high-signal news brief", "AI engineer", 1500, (
        "Write one card per numbered story, from that story's text only.",
        "Per card: a one-line headline, why it matters (technical or industry impact, no fluff), "
        "at most 5 concrete details, a category (Models, Research, Tools, Industry, Infrastructure) "
        "and a relevance level (Low, Medium, High).",
        "Keep explanations simple. Ignore hype and marketing language; rate promotional items Low.",
    )),
    StyleTemplate("focus", "small", "neutral, high-signal news brief", "AI engineer", 1500, (
        "Write one card per numbered story, from that story's text only.",
        "Same card fields as scan; rate a story Low if it is only loosely about the given topic.",
    )),
    StyleTemplate("scan_week", "mid", "analytical", "AI engineer", 1500, (
        "Describe what is changing, not just what happened.",
        "Name each numbered cluster and explain the direction of the shift, from that cluster's stories only.",
        "Ignore hype and marketing language.",
    )),
    StyleTemplate("search", "small", "clear and factual", "technical reader", 700, (
        "Summarize what the retrieved papers and posts say about the topic in one short paragraph.",
    )),
    StyleTemplate("link", "small", "precise", "expert annotator", 400, (
        "For each item, decide which listed concept the name means in its passage, judging only from the passage.",
        "Answer \"none\" when no option fits; never invent an ID.",
    )),
    # Mid tier: the small model with minimal thinking gave different answers to the same batch on repeated
    # runs; the mid tier gave the same answers three times (measured 2026-12-20). Answers are cached forever.
    StyleTemplate("prereq", "mid", "precise", "course designer", 400, (
        "For each pair of AI concepts, say which one builds on the other: \"A\" if B builds on A (a learner "
        "needs A to understand B), \"B\" if A builds on B, \"neither\" if neither needs the other (related "
        "topics, alternatives, or an application and a field it merely belongs to).",
        "A specific technique builds on the general ideas it uses, not the other way round; judge from the "
        "descriptions given and how the field is normally taught.",
        "Examples: probability theory / Bayes' theorem → A; BLEU / machine translation → B; "
        "k-means clustering / DBSCAN → neither.",
    ), version=3),
    # Phase 5b. No evidence: the model answers from how the field is taught (it was competitive with trained
    # classifiers in published work); `known: false` hands unfamiliar concepts to `links_sourced`.
    StyleTemplate("links", "mid", "precise", "course designer", 1500, (
        "For each AI concept, list what a learner must understand first and what is closely related, the way "
        "the field is normally taught.",
        "Foundations are direct: the concepts and components this one is built from or needs, typically 3 to "
        "8 (for U-Net: convolutional neural network, skip connection, image segmentation), not broad fields it "
        "belongs to and not distant basics.",
        "Related concepts are typically 4 to 8: its variants, alternatives, concepts used together with it, "
        "and methods or applications built on it; not its foundations again.",
        "Use the usual name of each concept, as its Wikipedia article title would give it; no explanations in "
        "the name.",
        "If you do not recognise a concept or know it only vaguely, set known to false and leave its lists "
        "empty; never guess.",
    ), version=3, evidence_rules=False),
    StyleTemplate("links_sourced", "mid", "precise", "course designer", 900, (
        "List what a learner must understand before the concept, and what is closely related, using only what "
        "the numbered evidence says.",
        "Every item cites at least one evidence ID in its sources; leave out anything the evidence does not "
        "support.",
        "Use the usual name of each concept, as its Wikipedia article title would give it.",
    )),
    StyleTemplate("isolate", "small", "clear and focused", "beginner", 500, (
        "Explain only the core idea of this one concept; do not introduce other concepts.",
        "Add one or two concrete examples.",
    )),
    StyleTemplate("learn", "mid", "friendly, like a good beginner blog post", "beginner, no jargon", 900, (
        "Four sections in order: what it is, how it works, an example, where it is used.",
        "No jargon and no academic tone; keep it intuitive.",
    )),
    StyleTemplate("explain", "small", "very simple, warm", "complete beginner", 400, (
        "Break the idea into very simple terms and use an everyday analogy.",
        "Keep it short.",
    )),
    StyleTemplate("deep", "mid", "technical and precise", "simple → intermediate → advanced", 1200, (
        "Build up in three stages: simple, intermediate, advanced; no sudden jumps.",
        "Number the important sub-ideas so they can be referenced.",
    )),
    StyleTemplate("working", "mid", "procedural", "intermediate", 600, (
        "Exactly six short steps in chronological order: start, next action, processing, decision, "
        "execution, result. One or two lines each. No theory dump.",
    )),
    StyleTemplate("compare", "mid", "structured and balanced", "intermediate", 900, (
        "Show the differences clearly as rows: aspect, A, B.",
        "Mention shared foundations briefly.",
    )),
    StyleTemplate("ask", "mid", "direct", "matches the question", 900, (
        "Answer the question directly first, then support it.",
    )),
    StyleTemplate("jargon", "small", "concise glossary", "beginner", 700, (
        "One plain line per term; no term explained with other unexplained jargon.",
    )),
    StyleTemplate("core", "small", "concise", "beginner", 900, (
        "For each key concept: what it is, why it exists, where it is used, related ideas.",
        "Not news and not one-time updates.",
    )),
    StyleTemplate("teach", "mid", "patient teacher", "beginner moving to intermediate", 900, (
        "One idea per lesson.",
        "Say explicitly how this lesson connects to the main concept being taught.",
        "Build on the lessons already taught (listed) without repeating them.",
    )),
    StyleTemplate("expand", "mid", "synthesizing", "intermediate", 1400, (
        "Combine all sources into ONE explanation; never list or dump articles one by one.",
        "Each section draws on several sources where they exist; say where sources agree or differ.",
    )),
    StyleTemplate("archive", "mid", "historical", "intermediate", 1200, (
        "Focus on how ideas evolved; avoid recent hype.",
        "Per milestone: concept, why it mattered, what came next, time period.",
        "Take every period from the dates of the evidence the milestone cites; never date from memory.",
    )),
    StyleTemplate("whatif", "mid", "careful and evidence-based", "researcher", 1200, (
        "Restate the idea, list related work, give a status (already exists, exists partially, new "
        "combination, possibly novel), explain why, say what is new, conclude briefly.",
        "Never exaggerate novelty or claim absolute originality; novelty is relative to the sources searched.",
    )),
    StyleTemplate("plan", "small", "exact", "n/a", 150, (
        "Turn the idea into short searches a paper search engine (arXiv, Semantic Scholar) answers well.",
        "Use the field's usual names for the techniques; never add claims, opinions or words not about the idea.",
    ), evidence_rules=False),
    StyleTemplate("translate", "small", "exact", "n/a", 120, (
        "Translate the user's request into one VectorScout command line using only the listed commands.",
        "Prefer the simplest command that does what was asked; put the subject in double quotes.",
        "If no listed command fits, set possible to false; never invent commands or options.",
    ), version=2, evidence_rules=False),
]

TEMPLATES: dict[str, StyleTemplate] = {t.command: t for t in _TEMPLATES}


def template_for(command: str) -> StyleTemplate:
    return TEMPLATES[command]

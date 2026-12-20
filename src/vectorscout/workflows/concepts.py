"""Concept workflow: linking with AI close calls, and online lookups (PLAN.md Phase 3; API_FLOW.md §6.2).

The Knowledge API links what it can without AI (dictionary, domain filter,
context). This workflow adds the two outside steps it must not take itself:

- close calls: names that context could not settle go to the small model in
  one batched call per run; each answer is remembered for good;
- lookups: a name the dictionary does not know is looked up on Wikidata
  once; an AI-related item becomes a canonical concept (with its Wikipedia
  redirects as other names), and provisional concepts with the same name are
  merged into it. A name nobody knows, found in the stored sources, becomes
  a provisional concept backed by those sources.
"""

from __future__ import annotations

import re
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field

from vectorscout.ai import prompts
from vectorscout.ai.answers import SenseChoices
from vectorscout.ai.client import AIClient, AIError, AIUnavailable
from vectorscout.ai.templates import template_for
from vectorscout.fetch.adapters.base import AdapterError
from vectorscout.fetch.adapters.wikidata import WikidataItem
from vectorscout.fetch.http import FetchError
from vectorscout.fetch.limiter import RateLimited
from vectorscout.fetch.pipeline import FetchPipeline, describe
from vectorscout.knowledge.api import KnowledgeAPI, LinkReport
from vectorscout.knowledge.concepts import provisional
from vectorscout.knowledge.dictionary import WIKIDATA_URL, WIKIPEDIA_URL, is_exact_case, normalize
from vectorscout.knowledge.linking import CloseCall, singular
from vectorscout.knowledge.retrieval import Evidence
from vectorscout.storage.repos.concepts import ConceptRow, NewConcept

MAX_CLOSE_CALLS = 12  # per AI call; the rest stay unlinked (precision first)
LOOKUP_WAIT_S = 3.0  # after the papers arrive; a slower lookup is settled on a later search
LOOKUP_MISS_DAYS = 30  # a name Wikidata did not know is asked again after this
# Items that share a name with a concept but are not one: people, papers, places, companies, creative works.
NOT_CONCEPTS = frozenset({"Q5", "Q13442814", "Q580922", "Q1266946", "Q4830453", "Q43229", "Q783794", "Q891723",
                          "Q7725634", "Q571", "Q11424", "Q7889", "Q482994", "Q134556", "Q486972", "Q515", "Q532",
                          "Q12308941", "Q202444"})
AI_DOMAIN = re.compile(
    r"machine learning|artificial intelligence|\bAI\b|neural|deep learning|language model|transformer|"
    r"natural language|computer vision|reinforcement learning|algorithm|statistic|probabilit|optimi[sz]ation|"
    r"mathematic|linear algebra|computer science|computing|software|data|model|learning|inference|robot|"
    r"speech|image|vision|text|token|benchmark|dataset|prompt",
    re.IGNORECASE,
)


@dataclass
class LinkSummary:
    chunks: int = 0
    mentions: int = 0
    concepts: set[str] = field(default_factory=set)
    new_concepts: list[str] = field(default_factory=list)
    asked: int = 0  # close calls sent to the AI
    skipped: int = 0  # close calls left unlinked (no AI, or over the batch limit)
    problems: list[str] = field(default_factory=list)

    def add(self, report: LinkReport) -> None:
        self.chunks += report.chunks
        self.mentions += report.mentions
        self.concepts |= report.concepts
        self.new_concepts += report.new_concepts


class ConceptWorkflow:
    def __init__(self, knowledge: KnowledgeAPI, fetch: FetchPipeline | None, ai: AIClient | None) -> None:
        self.knowledge = knowledge
        self.fetch = fetch
        self.ai = ai

    # -- linking -------------------------------------------------------------------

    def link(self, document_ids: list[int] | None = None, path_id: int | None = None) -> LinkSummary:
        summary = LinkSummary()
        report = self.knowledge.link_concepts(document_ids, path_id)
        summary.add(report)
        self._close_calls(report.close_calls, summary)
        return summary

    def _close_calls(self, calls: list[CloseCall], summary: LinkSummary) -> None:
        if not calls:
            return
        unique = list({c.key: c for c in calls}.values())
        batch, rest = unique[:MAX_CLOSE_CALLS], unique[MAX_CLOSE_CALLS:]
        summary.skipped += len(rest)
        if self.ai is None:
            summary.skipped += len(batch)
            return
        try:
            choices, model = self.decide(batch)
        except AIUnavailable:
            summary.skipped += len(batch)
            return
        except AIError as exc:
            summary.skipped += len(batch)
            summary.problems.append(f"Some ambiguous names were left unlinked ({exc})")
            return
        summary.asked += len(batch)
        same = [c for c in calls if c.key in choices]
        summary.mentions += self.knowledge.apply_decisions(same, choices, model)
        summary.concepts |= {v for v in choices.values() if v}

    def decide(self, calls: list[CloseCall]) -> tuple[dict[str, str | None], str]:
        """One small-model call for a batch of close calls → {close-call key: concept ID or None}."""
        doc_ids = list({c.chunk.document_id for c in calls})
        docs = self.knowledge.documents(doc_ids)
        evidence: list[Evidence] = []
        for c in calls:
            if c.chunk.document_id in docs and all(e.chunk_id != c.chunk.id for e in evidence):
                evidence.append(Evidence(docs[c.chunk.document_id], c.chunk.id, c.chunk.text, 0.0, True))
        sid = {ne.evidence.chunk_id: ne.id for ne in prompts.number_evidence(evidence)}
        lines = ["Which concept does each name mean in its passage?"]
        options: dict[int, set[str]] = {}
        for n, c in enumerate(calls, 1):
            lines.append(f'{n}. The name "{c.surface}" in [{sid.get(c.chunk.id, "S1")}]. Options:')
            for cand in c.candidates:
                lines.append(f"   - {cand.id}: {cand.label} — {cand.description or 'no description'}")
            lines.append("   - none: none of these")
            options[n] = {cand.id for cand in c.candidates}

        def check(answer: SenseChoices) -> list[str]:
            problems = []
            seen = {ch.item for ch in answer.choices}
            if seen != set(options):
                problems.append(f"answer every item 1–{len(options)} exactly once")
            for ch in answer.choices:
                if ch.item in options and ch.concept != "none" and ch.concept not in options[ch.item]:
                    problems.append(f"item {ch.item}: {ch.concept!r} is not one of its options")
            return problems

        result = self.ai.ask(template_for("link"), SenseChoices, evidence, "\n".join(lines), check=check)
        by_item = {ch.item: (None if ch.concept == "none" else ch.concept) for ch in result.answer.choices}
        return {c.key: by_item.get(n) for n, c in enumerate(calls, 1)}, result.model

    # -- names -----------------------------------------------------------------------

    def start_lookup(self, name: str) -> Future | None:
        """Begin an online lookup for a name the dictionary does not know (None: known, cached or offline)."""
        if self.fetch is None or self.knowledge.resolve_concept(name, fuzzy=False).found:
            return None
        looked_up, _ = self.knowledge.concept_lookup_cached(name, LOOKUP_MISS_DAYS * 86400)
        if looked_up:
            return None
        return self.fetch.lookup_concept_async(name)

    def topic_concept(self, topic: str, lookup: Future | None, summary: LinkSummary) -> ConceptRow | None:
        """The concept a searched topic names: known, found online, or provisional from the stored sources."""
        res = self.knowledge.resolve_concept(topic, fuzzy=False)
        if res.found:
            return res.concept
        if res.candidates:
            return res.candidates[0]
        looked_up, cached = self.knowledge.concept_lookup_cached(topic, LOOKUP_MISS_DAYS * 86400)
        if looked_up and cached:
            return self.knowledge.concepts.get(cached)
        if lookup is not None:
            try:
                items = lookup.result(timeout=LOOKUP_WAIT_S)
            except FutureTimeout:
                return self._provisional_topic(topic, summary, final=False)
            except (RateLimited, FetchError, AdapterError) as exc:
                summary.problems.append(describe("wikidata", exc))
                items = None
            if items is not None:
                row = self._accept(topic, items, summary)
                self.knowledge.remember_lookup(topic, row.id if row else None)
                if row is not None:
                    return row
        return self._provisional_topic(topic, summary)

    def _accept(self, name: str, items: list[WikidataItem], summary: LinkSummary) -> ConceptRow | None:
        """The first item named like `name` that is about AI (description, or linked to a known concept)."""
        wanted = {normalize(name), singular(normalize(name))}
        for item in items:
            names = {normalize(n) for n in (item.label, *item.aliases, item.matched)}
            named = bool(wanted & (names | {singular(n) for n in names}))
            about_ai = bool(AI_DOMAIN.search(item.description)) or bool(self.knowledge.known_concepts(item.links))
            if not (named and about_ai) or item.links & NOT_CONCEPTS:
                continue
            aliases = [(item.label, "label"), *((a, "wikidata_alias") for a in item.aliases)]
            if item.wikipedia_title and self.fetch is not None:
                try:
                    aliases += [(r, "wikipedia_redirect") for r in self.fetch.wikipedia_redirects(item.wikipedia_title)]
                except RateLimited:
                    pass  # other names can wait; Wikidata's aliases are enough for now
                except (FetchError, AdapterError) as exc:
                    summary.problems.append(describe("wikipedia", exc))
            concept = NewConcept(
                id=item.id, label=item.label, description=item.description or None, status="canonical",
                origin="lookup", wikidata_url=WIKIDATA_URL + item.id,
                wikipedia_url=WIKIPEDIA_URL + item.wikipedia_title.replace(" ", "_") if item.wikipedia_title else None,
                aliases=[(a, normalize(a), o) for a, o in aliases if normalize(a)],
            )
            row, report = self.knowledge.add_concept(concept)
            summary.add(report)
            return row
        return None

    def _provisional_topic(self, topic: str, summary: LinkSummary, final: bool = True) -> ConceptRow | None:
        """A topic nobody has an entry for, but the stored sources use: a provisional concept (multi-word or
        acronym names only, so a stray word does not become a concept). Not made while a lookup is pending."""
        norm = normalize(topic)
        if not final or (" " not in norm and not is_exact_case(topic)):
            return None
        row, report = self.knowledge.add_concept(provisional(topic, "topic", [(topic, "user")]))
        summary.add(report)
        if row is not None and row.id in report.concepts:
            summary.new_concepts.append(row.id)
            return row
        return None


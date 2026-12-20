"""Graph workflow: a concept's prerequisite graph, built and checked on first use (PLAN.md Phase 5).

1. The bundled graph is installed on first use (no requests, no AI).
2. A canonical concept outside the bundle is built once from Wikidata and
   Wikipedia (two requests; the Wikimedia limits make this about 6–12 s
   without VECTORSCOUT_CONTACT).
3. Uncertain links near the concept go to the mid-tier model in one batched call
   (≤ 20 pairs a call, at most three calls a run: links into the concept first,
   then into the prerequisites just accepted); each answer is kept for good.
4. Afterwards `prerequisites` is a pure read.

Without AI credentials the graph shows only links the structure supports, and
says how many uncertain ones were left out.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from vectorscout.ai.answers import PrereqVerdicts
from vectorscout.ai.client import AIClient, AIError, AIUnavailable
from vectorscout.ai.templates import template_for
from vectorscout.fetch.adapters.base import AdapterError
from vectorscout.fetch.http import FetchError
from vectorscout.fetch.limiter import RateLimited
from vectorscout.fetch.pipeline import FetchPipeline, describe
from vectorscout.knowledge.api import KnowledgeAPI
from vectorscout.knowledge.graph.store import DEFAULT_DEPTH, PendingPair, PrereqGraph

CHECK_BATCH = 20
MAX_CHECK_CALLS = 3  # per run; what is left continues on the next use (no pair is ever asked twice)


@dataclass
class GraphReport:
    graph: PrereqGraph | None
    built_online: bool = False
    links_added: int = 0
    checked: int = 0  # uncertain links answered by the AI in this run
    from_cache: int = 0  # ... answered earlier
    problems: list[str] = field(default_factory=list)


class GraphWorkflow:
    def __init__(self, knowledge: KnowledgeAPI, fetch: FetchPipeline | None, ai: AIClient | None) -> None:
        self.knowledge = knowledge
        self.fetch = fetch
        self.ai = ai

    @property
    def graph(self):
        return self.knowledge.graph

    def prerequisites(self, concept_id: str, depth: int = DEFAULT_DEPTH) -> GraphReport:
        report = GraphReport(None)
        self.graph.ensure()
        if self.graph.needs_build(concept_id):
            self._build(concept_id, depth, report)
        self._check(concept_id, depth, report)
        report.graph = self.graph.prerequisites(concept_id, depth, with_evidence=True)
        return report

    def _build(self, concept_id: str, depth: int, report: GraphReport) -> None:
        if self.fetch is None:
            return
        row = self.knowledge.concepts.get(concept_id)
        title = row.wikipedia_url.rsplit("/", 1)[1].replace("_", " ") if row and row.wikipedia_url else None
        try:
            entity, links, intro = self.fetch.concept_graph_data(concept_id, title)
        except RateLimited as exc:
            report.problems.append(describe("wikidata", exc))
            return  # tried again next time
        except (FetchError, AdapterError) as exc:
            report.problems.append(describe("wikipedia" if "wikipedia" in str(exc).lower() else "wikidata", exc))
            self.graph.mark_failed(concept_id, depth)
            return
        report.links_added = self.graph.add_live_evidence(concept_id, entity, links, intro, depth)
        report.built_online = True

    def _check(self, concept_id: str, depth: int, report: GraphReport) -> None:
        """Level by level: links into the concept first; then links into the prerequisites just accepted."""
        calls = 0
        asked: set[int] = set()
        while True:
            fresh: list[PendingPair] = []
            for pair in self.graph.pending_pairs(concept_id, depth):
                if pair.edge_id in asked:
                    continue
                cached = self.graph.cached_check(pair.key)
                if cached is not None:
                    self.graph.apply_check(pair, cached.get("first"), cached.get("model", "cached"), remember=False)
                    report.from_cache += 1
                else:
                    fresh.append(pair)
            if not fresh or self.ai is None or calls >= MAX_CHECK_CALLS:
                return
            batch = fresh[:CHECK_BATCH]
            asked.update(p.edge_id for p in batch)
            calls += 1
            try:
                answers, model = self.decide(batch)
            except AIUnavailable:
                return
            except AIError as exc:
                report.problems.append(f"Some uncertain prerequisite links were left out ({exc})")
                return
            for pair in batch:
                self.graph.apply_check(pair, answers[pair.edge_id], model)
            report.checked += len(batch)

    def decide(self, pairs: list[PendingPair]) -> tuple[dict[int, str | None], str]:
        """One mid-tier call → {edge ID: the concept to learn first, or None}."""
        lines = ["For each pair, which concept must a learner understand first?"]
        for n, p in enumerate(pairs, 1):
            lines.append(f"{n}. A: {p.pre.label} — {p.pre.description or 'no description'}")
            lines.append(f"   B: {p.post.label} — {p.post.description or 'no description'}")

        def check(answer: PrereqVerdicts) -> list[str]:
            items = [v.item for v in answer.verdicts]
            if sorted(items) != list(range(1, len(pairs) + 1)):
                return [f"answer every item 1–{len(pairs)} exactly once"]
            return []

        result = self.ai.ask(template_for("prereq"), PrereqVerdicts, [], "\n".join(lines), check=check)
        by_item = {v.item: v.first for v in result.answer.verdicts}
        out: dict[int, str | None] = {}
        for n, p in enumerate(pairs, 1):
            first = by_item.get(n, "neither")
            out[p.edge_id] = p.pre.id if first == "A" else p.post.id if first == "B" else None
        return out, result.model

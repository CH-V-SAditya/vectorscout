"""Graph workflow: a concept's prerequisite graph, built and checked on first use (PLAN.md Phase 5).

1. The bundled graph is installed on first use (no requests, no AI).
2. A canonical concept outside the bundle is built once from Wikidata and
   Wikipedia (two requests; the Wikimedia limits make this about 6–12 s
   without VECTORSCOUT_CONTACT).
3. Phase 5b: the mid-tier model proposes the foundations and related concepts
   of the concept and up to five of its direct prerequisites (one call a run,
   each answer kept for good); a concept the model does not know goes to the
   research graph (workflows/concept_research.py: Tavily search, when its key is set,
   with the Wikipedia lead and stored papers and posts; cited answers).
4. Uncertain links into concepts without a proposal go to the mid-tier model in one batched call
   (≤ 20 pairs a call, at most three calls a run: links into the concept first,
   then into the prerequisites just accepted); each answer is kept for good.
5. Afterwards `prerequisites` is a pure read.

Without AI credentials the graph shows only links the structure supports, and
says how many uncertain ones were left out.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from vectorscout.ai.answers import MAX_LINKS, ConceptLinks, ConceptLinksBatch, PrereqVerdicts, SourcedLinks
from vectorscout.ai.client import AIClient, AIError, AIUnavailable
from vectorscout.ai.templates import template_for
from vectorscout.fetch.adapters.base import AdapterError
from vectorscout.fetch.http import FetchError
from vectorscout.fetch.limiter import RateLimited
from vectorscout.fetch.pipeline import FetchPipeline, describe
from vectorscout.knowledge.api import KnowledgeAPI
from vectorscout.knowledge.graph.store import (
    DEFAULT_DEPTH,
    SECOND_RESEARCH,
    SECOND_STRUCTURE,
    PendingPair,
    PrereqGraph,
    Proposal,
)
from vectorscout.knowledge.retrieval import Evidence
from vectorscout.storage.repos.documents import DocumentRow

CHECK_BATCH = 20
MAX_CHECK_CALLS = 3  # per run; what is left continues on the next use (no pair is ever asked twice)
PROPOSE_BATCH = 6  # the concept and up to five of its direct prerequisites, in one call a run
RESEARCH_DOCS = 4  # stored papers and posts given as evidence for a concept the model does not know
# The Wikipedia lead as research evidence (then Tavily skips wikipedia.org). Settled by the A–D evaluation
# (PLAN.md Phase 5b step 4).
RESEARCH_WIKIPEDIA_LEAD = True
RESEARCH_PER_RUN = 3  # concepts researched in one run (≤ 2 searches and 2 calls each); the rest on later uses


@dataclass
class GraphReport:
    graph: PrereqGraph | None
    built_online: bool = False
    links_added: int = 0
    checked: int = 0  # uncertain links answered by the AI in this run
    from_cache: int = 0  # ... answered earlier
    proposed: int = 0  # concepts whose links the model proposed in this run
    researched: int = 0  # ... researched from sources, because the model did not know them
    links_proposed: int = 0  # links added or confirmed by proposals
    searched: int = 0  # web searches made in this run (one Tavily credit each)
    search_failed: bool = False  # no more searches this run (rate limit, refused key, credits used up)
    problems: list[str] = field(default_factory=list)


class GraphWorkflow:
    def __init__(self, knowledge: KnowledgeAPI, fetch: FetchPipeline | None, ai: AIClient | None) -> None:
        self.knowledge = knowledge
        self.fetch = fetch
        self.ai = ai
        self.progress: Callable[[str], None] | None = None  # one line before each slow step (P6 commands)
        self._unavailable = False  # a call found no AI credentials: show the structure, research nothing

    @property
    def ai_off(self) -> bool:
        """No AI client, or it has no credentials (found on the first call)."""
        return self.ai is None or self._unavailable

    def _say(self, text: str) -> None:
        if self.progress is not None:
            self.progress(text)

    @property
    def graph(self):
        return self.knowledge.graph

    @property
    def can_search(self) -> bool:
        return self.fetch is not None and self.fetch.can_search_web

    def prerequisites(self, concept_id: str, depth: int = DEFAULT_DEPTH, *, all_links: bool = False) -> GraphReport:
        """By default only confirmed links: the model and a second source agree (Tavily research, or structure when
        search is off). `all_links` adds the suggested ones (PLAN.md Phase 5b step 6)."""
        report = GraphReport(None)
        self.graph.ensure()
        if self.graph.needs_build(concept_id):
            self._build(concept_id, depth, report)
        self._propose(concept_id, report)
        self._research_round(concept_id, report)
        self._check(concept_id, depth, report)
        second = SECOND_RESEARCH if self.can_search else SECOND_STRUCTURE
        # without AI nothing can be confirmed: the structure's links are shown, none of them marked confirmed
        strict = not all_links and not self.ai_off
        report.graph = self.graph.prerequisites(concept_id, depth, with_evidence=True, confirmed_only=strict,
                                                second=second)
        return report

    def _build(self, concept_id: str, depth: int, report: GraphReport) -> None:
        if self.fetch is None:
            return
        row = self.knowledge.concepts.get(concept_id)
        self._say(f"Reading Wikidata and Wikipedia about {row.label if row else concept_id} (first time only)…")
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

    # -- Phase 5b: proposals ---------------------------------------------------------------------

    def _propose(self, concept_id: str, report: GraphReport) -> None:
        if self.ai is None or self.knowledge.concepts.get(concept_id) is None:
            return
        version = template_for("links").version
        direct = self.graph.prerequisites(concept_id, 1)
        candidates = [concept_id, *(direct.prerequisites_of(concept_id) if direct else [])]
        todo = [c for c in candidates if self.graph.cached_proposal(c, "links", version) is None][:PROPOSE_BATCH]
        if not todo:
            return
        self._say(f"Asking the model for the foundations of {len(todo)} concept{'s' if len(todo) != 1 else ''}…")
        try:
            proposals, model = self.propose(todo)
        except AIUnavailable:
            self._unavailable = True
            return
        except AIError as exc:
            report.problems.append(f"The AI could not propose links this time ({exc})")
            return
        for proposal in proposals:
            result = self.graph.apply_proposal(proposal, f"ai:{model}")
            self.graph.remember_proposal(proposal, "links", version, model)
            report.links_proposed += result.agreed + result.added + result.reversed + result.related
        report.proposed += len(proposals)

    def _research_round(self, concept_id: str, report: GraphReport) -> None:
        """Research the concept and then its direct prerequisites, at most RESEARCH_PER_RUN a run (each once).
        With a Tavily key every concept is researched: that is what confirms the model's links. Without one,
        only concepts the model does not know are (from the Wikipedia lead and stored sources)."""
        if self.ai_off or self.knowledge.concepts.get(concept_id) is None:
            return
        links_v, sourced_v = template_for("links").version, template_for("links_sourced").version
        direct = self.graph.prerequisites(concept_id, 1)
        done = 0
        for cid in [concept_id, *(direct.prerequisites_of(concept_id) if direct else [])]:
            if done >= RESEARCH_PER_RUN:
                return
            if self.graph.cached_proposal(cid, "links_sourced", sourced_v) is not None:
                continue
            proposal = self.graph.cached_proposal(cid, "links", links_v)
            unknown = proposal is not None and not proposal.known
            if (self.can_search and not report.search_failed) or unknown:
                done += 1
                self._research(cid, report)

    def propose(self, concept_ids: list[str]) -> tuple[list[Proposal], str]:
        """One mid-tier call → each concept's proposed foundations and related concepts, names resolved."""
        rows = self.knowledge.concepts.get_many(concept_ids)
        ids = [c for c in concept_ids if c in rows]
        lines = ["For each concept, list its foundations and its closely related concepts."]
        lines += [f"{n}. {rows[c].label} — {rows[c].description or 'no description'}" for n, c in enumerate(ids, 1)]

        def check(answer: ConceptLinksBatch) -> list[str]:
            if sorted(e.item for e in answer.concepts) != list(range(1, len(ids) + 1)):
                return [f"answer every item 1–{len(ids)} exactly once"]
            return []

        result = self.ai.ask(template_for("links"), ConceptLinksBatch, [], "\n".join(lines), check=check)
        by_item = {e.item: e for e in result.answer.concepts}
        return [self._resolve(c, by_item[n]) for n, c in enumerate(ids, 1)], result.model

    def _resolve(self, concept_id: str, entry: ConceptLinks | SourcedLinks,
                 urls: dict[str, str] | None = None) -> Proposal:
        proposal = Proposal(concept_id, getattr(entry, "known", True))
        if not proposal.known:
            return proposal
        seen: set[str] = set()
        for item in entry.foundations[:MAX_LINKS]:
            cid = self.graph.resolve_name(item.name, concept_id)
            url = _first_url(item, urls)
            if cid is None or (urls is not None and url is None):
                proposal.unresolved.append((item.name, "foundation"))
            elif cid not in seen:
                seen.add(cid)
                proposal.foundations.append((cid, item.why, url or ""))
        for item in entry.related[:MAX_LINKS]:
            cid = self.graph.resolve_name(item.name, concept_id)
            url = _first_url(item, urls)
            if cid is None or (urls is not None and url is None):
                proposal.unresolved.append((item.name, "related"))
            elif cid not in seen:
                seen.add(cid)
                proposal.related.append((cid, item.relation, item.why, url or ""))
        return proposal

    def _research(self, concept_id: str, report: GraphReport) -> None:
        """The research graph for one concept (Tavily search + the model, cited sources)."""
        from vectorscout.workflows.concept_research import ResearchGraph

        version = template_for("links_sourced").version
        if self.graph.cached_proposal(concept_id, "links_sourced", version) is not None:
            return
        row = self.knowledge.concepts.get(concept_id)
        self._say(f"Researching {row.label}{' on the web' if self.can_search and not report.search_failed else ''}…")
        evidence = self._research_evidence(row, report)
        research = ResearchGraph(self.ai, self.fetch, self._resolve, exclude_wikipedia=RESEARCH_WIKIPEDIA_LEAD,
                                 search=not report.search_failed)
        result = research.run(concept_id, row.label, row.description, evidence)
        report.searched += result.searches
        report.search_failed = report.search_failed or result.search_failed
        report.problems += [p for p in result.problems if p not in report.problems]
        if result.proposal is None:
            return  # nothing to go on, or the call failed: the structural graph stands; tried again next time
        links = self.graph.apply_proposal(result.proposal, f"ai:{result.model}", kind="ai_research")
        self.graph.remember_proposal(result.proposal, "links_sourced", version, result.model)
        report.researched += 1
        report.links_proposed += links.agreed + links.added + links.reversed + links.related

    def _research_evidence(self, row, report: GraphReport) -> list[Evidence]:
        """What VectorScout already has: the Wikipedia lead (unless switched off) and stored papers and posts."""
        evidence: list[Evidence] = []
        if RESEARCH_WIKIPEDIA_LEAD and self.fetch is not None and row.wikipedia_url:
            title = row.wikipedia_url.rsplit("/", 1)[1].replace("_", " ")
            try:
                intro = self.fetch.wikipedia_intro(title)
            except RateLimited as exc:
                report.problems.append(describe("wikipedia", exc))
                intro = ""
            except (FetchError, AdapterError):
                intro = ""
            if intro:
                doc = DocumentRow(-1, "encyclopedia", f"{title} (Wikipedia)", row.wikipedia_url, "Wikipedia", [],
                                  None, None, {})
                evidence.append(Evidence(doc, -1, intro, 0.0, True))
        docs = self.knowledge.documents_mentioning(row.id)[:RESEARCH_DOCS]
        return evidence + self.knowledge.lead_evidence(docs)

    def _check(self, concept_id: str, depth: int, report: GraphReport) -> None:
        """Level by level: links into the concept first; then links into the prerequisites just accepted.

        A concept whose links the model already proposed is not asked about again: its structural guesses
        that the proposal left out stay unshown (measured: asking lowered precision from 0.70 to 0.43)."""
        calls = 0
        asked: set[int] = set()
        version = template_for("links").version
        proposed: dict[str, bool] = {}

        def has_proposal(cid: str) -> bool:
            if cid not in proposed:
                found = self.graph.cached_proposal(cid, "links", version)
                proposed[cid] = found is not None and found.known
            return proposed[cid]

        while True:
            fresh: list[PendingPair] = []
            for pair in self.graph.pending_pairs(concept_id, depth):
                if pair.edge_id in asked:
                    continue
                cached = self.graph.cached_check(pair.key)
                if cached is not None:
                    self.graph.apply_check(pair, cached.get("first"), cached.get("model", "cached"), remember=False)
                    report.from_cache += 1
                elif not has_proposal(pair.post.id):
                    fresh.append(pair)
            if not fresh or self.ai_off or calls >= MAX_CHECK_CALLS:
                return
            batch = fresh[:CHECK_BATCH]
            self._say(f"Checking {len(batch)} uncertain link{'s' if len(batch) != 1 else ''}…")
            asked.update(p.edge_id for p in batch)
            calls += 1
            try:
                answers, model = self.decide(batch)
            except AIUnavailable:
                self._unavailable = True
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


def _first_url(item, urls: dict[str, str] | None) -> str | None:
    """The first cited evidence's URL (research answers); None when it cites nothing valid."""
    if urls is None:
        return None
    return next((urls[s.strip("[] ")] for s in getattr(item, "sources", []) if s.strip("[] ") in urls), None)

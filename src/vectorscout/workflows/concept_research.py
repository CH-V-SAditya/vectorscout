"""Concept research graph (PLAN.md Phase 5b step 4; the one LangGraph exception in §5).

    START → search → propose → weak and budget left? → refine → search → propose → combine → END
                                └──────── otherwise ───────────────────────────────┘

- The nodes are VectorScout's own functions: the Tavily adapter (through the
  fetch pipeline, its limiter and log) and the AI client (its prompts, token
  log and citation checks). No LangChain model, tool or retriever wrappers.
- The route is decided in code from the answer (how many cited links resolve
  to dictionary concepts), never by the model choosing tools.
- Hard limits: MAX_SEARCHES Tavily searches and MAX_CALLS model calls per
  concept, and a recursion limit on the graph. No checkpointer: it runs in
  memory inside one command; the caller caches the result for good.
- LangSmith tracing is forced off: nothing leaves the machine except the
  search and the model call.
- LangGraph is imported only when research runs (about 1.4 s), so it never
  slows the shell's start.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, TypedDict

from vectorscout.ai.answers import SourcedLinks
from vectorscout.ai.client import AIClient, AIError, AIUnavailable
from vectorscout.ai.templates import template_for
from vectorscout.fetch.adapters import tavily
from vectorscout.fetch.adapters.base import AdapterError
from vectorscout.fetch.http import FetchError
from vectorscout.fetch.limiter import RateLimited
from vectorscout.fetch.pipeline import FetchPipeline, describe
from vectorscout.knowledge.graph.store import Proposal
from vectorscout.knowledge.retrieval import Evidence
from vectorscout.storage.repos.documents import DocumentRow

MAX_SEARCHES = 2
MAX_CALLS = 2
STRONG_LINKS = 3  # fewer cited links that resolve than this, and the graph searches once more
RECURSION_LIMIT = 12

Resolver = Callable[[str, SourcedLinks, dict[str, str]], Proposal]


class ResearchState(TypedDict, total=False):
    queries: list[str]
    web: list[Evidence]
    rounds: list[Proposal]
    searches: int
    calls: int
    model: str
    problems: list[str]
    stop: bool  # a search or call failed: no further rounds
    search_failed: bool


@dataclass
class ResearchResult:
    proposal: Proposal | None  # None: nothing to go on, or the call failed
    model: str = ""
    searches: int = 0
    calls: int = 0
    problems: list[str] = field(default_factory=list)
    search_failed: bool = False  # rate-limited, refused or used up: no more searches this run


def first_query(label: str, description: str | None) -> str:
    return f"{label}: {description}" if description else label


def refined_query(label: str) -> str:
    return f"{label} explained: prerequisites, background concepts and related methods"


def strength(proposal: Proposal) -> int:
    return len(proposal.foundations) + len(proposal.related)


def combine(rounds: Sequence[Proposal], concept_id: str) -> Proposal:
    """Links from every round, once each; the later round (which saw more evidence) first."""
    out = Proposal(concept_id, True)
    seen: set[str] = set()
    for p in reversed(rounds):
        for item in p.foundations:
            if item[0] not in seen:
                seen.add(item[0])
                out.foundations.append(item)
        for item in p.related:
            if item[0] not in seen:
                seen.add(item[0])
                out.related.append(item)
        out.unresolved += [u for u in p.unresolved if u not in out.unresolved]
    return out


def web_evidence(results: Sequence[tavily.WebResult]) -> list[Evidence]:
    out = []
    for r in results:
        host = r.url.split("/")[2].removeprefix("www.")
        doc = DocumentRow(-1, "web", r.title, r.url, host, [], r.published_at, None, {})
        out.append(Evidence(doc, -1, r.content, r.score, True))
    return out


class ResearchGraph:
    def __init__(self, ai: AIClient, fetch: FetchPipeline | None, resolve: Resolver, *,
                 exclude_wikipedia: bool = True, search: bool = True) -> None:
        self.ai = ai
        self.fetch = fetch
        self.resolve = resolve
        self.exclude_wikipedia = exclude_wikipedia  # its lead is already evidence when this is True
        self.search = search  # False after a search failed earlier in the same run

    @property
    def can_search(self) -> bool:
        return self.search and self.fetch is not None and self.fetch.can_search_web

    def run(self, concept_id: str, label: str, description: str | None,
            base_evidence: Sequence[Evidence]) -> ResearchResult:
        from langgraph.graph import END, START, StateGraph
        from langsmith.run_helpers import tracing_context

        base = list(base_evidence)
        task = f"The concept: {label} — {description or 'no description'}"

        def search(state: ResearchState) -> dict[str, Any]:
            query = state["queries"][-1]
            problems = list(state.get("problems", []))
            try:
                results = self.fetch.search_web(query, exclude_wikipedia=self.exclude_wikipedia)
            except RateLimited as exc:
                return {"problems": [*problems, describe("tavily", exc)], "stop": True, "search_failed": True}
            except FetchError as exc:
                return {"problems": [*problems, f"Web search was skipped: {tavily.problem(exc.status)}"],
                        "stop": True, "search_failed": True}  # an error status is not charged
            except AdapterError as exc:
                return {"problems": [*problems, describe("tavily", exc)], "stop": True,
                        "searches": state.get("searches", 0) + 1}
            seen = {e.document.url for e in state.get("web", [])}
            fresh = [e for e in web_evidence(results) if e.document.url not in seen]
            return {"web": [*state.get("web", []), *fresh], "searches": state.get("searches", 0) + 1}

        def propose(state: ResearchState) -> dict[str, Any]:
            evidence = base + state.get("web", [])
            if not evidence:
                return {"stop": True}
            try:
                result = self.ai.ask(template_for("links_sourced"), SourcedLinks, evidence, task)
            except AIUnavailable:
                return {"stop": True}
            except AIError as exc:
                problem = f"The AI could not research {label} this time ({exc})"
                return {"problems": [*state.get("problems", []), problem], "stop": True,
                        "calls": state.get("calls", 0) + 1}
            urls = {ne.id: ne.evidence.document.url for ne in result.sources}
            proposal = self.resolve(concept_id, result.answer, urls)
            return {"rounds": [*state.get("rounds", []), proposal], "calls": state.get("calls", 0) + 1,
                    "model": result.model}

        def refine(state: ResearchState) -> dict[str, Any]:
            return {"queries": [*state["queries"], refined_query(label)]}

        def after_propose(state: ResearchState) -> str:
            rounds = state.get("rounds", [])
            if (state.get("stop") or not rounds or not self.can_search or strength(rounds[-1]) >= STRONG_LINKS
                    or state.get("searches", 0) >= MAX_SEARCHES or state.get("calls", 0) >= MAX_CALLS):
                return "done"
            return "refine"

        def after_search(state: ResearchState) -> str:
            # a failed second search still proposes from what the first found; a failed first one from the rest
            if state.get("stop") and state.get("rounds"):
                return "done"
            return "propose"

        graph = StateGraph(ResearchState)
        graph.add_node("search", search)
        graph.add_node("propose", propose)
        graph.add_node("refine", refine)
        graph.add_conditional_edges(START, lambda s: "search" if self.can_search else "propose",
                                    {"search": "search", "propose": "propose"})
        graph.add_conditional_edges("search", after_search, {"propose": "propose", "done": END})
        graph.add_conditional_edges("propose", after_propose, {"refine": "refine", "done": END})
        graph.add_edge("refine", "search")

        start: ResearchState = {"queries": [first_query(label, description)], "web": [], "rounds": [],
                                "searches": 0, "calls": 0, "model": "", "problems": [], "stop": False}
        with tracing_context(enabled=False):
            final = graph.compile().invoke(start, {"recursion_limit": RECURSION_LIMIT})
        rounds = final.get("rounds", [])
        return ResearchResult(combine(rounds, concept_id) if rounds else None, final.get("model", ""),
                              final.get("searches", 0), final.get("calls", 0), final.get("problems", []),
                              bool(final.get("search_failed")))

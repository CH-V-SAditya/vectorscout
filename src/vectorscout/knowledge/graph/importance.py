"""Concept importance inside a domain, for `core` (PLAN.md Phase 5). No AI.

A domain ("computer vision") is a concept. Its members are the concepts under
it in the Wikidata hierarchy (subclass / part / instance, a few levels down)
and the concepts whose own Wikipedia lead names the domain and that build on
it (RefD > 0): "object detection", not "machine learning". A member is
important when:

- many other members build on it (prerequisite links, followed through);
- the stored papers and posts mention it often, in many documents;
- the domain's own article names it in its lead section.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from vectorscout.knowledge.graph.order import Edge

MEMBER_DEPTH = 3
W_FOUNDATION = 0.5
W_USE = 0.3
W_LEAD = 0.2


@dataclass(frozen=True)
class Importance:
    concept_id: str
    score: float
    dependents: int  # members that build on it
    doc_count: int
    source_count: int


def members(domain: str, hierarchy: Iterable[tuple[str, str]], linked: Iterable[str]) -> set[str]:
    """`hierarchy` holds (narrower, broader) pairs."""
    children: dict[str, set[str]] = defaultdict(set)
    parents: dict[str, set[str]] = defaultdict(set)
    for narrow, broad in hierarchy:
        children[broad].add(narrow)
        parents[narrow].add(broad)
    found: set[str] = set()
    frontier = {domain}
    for _ in range(MEMBER_DEPTH):
        frontier = {c for node in frontier for c in children.get(node, ())} - found - {domain}
        found |= frontier
    ancestors: set[str] = set()
    frontier = {domain}
    while frontier:
        frontier = {p for node in frontier for p in parents.get(node, ())} - ancestors
        ancestors |= frontier
    return (found | set(linked)) - ancestors - {domain}


def rank(domain: str, member_ids: set[str], prerequisites: Iterable[Edge], lead: set[str],
         doc_counts: Mapping[str, int], source_counts: Mapping[str, int]) -> list[Importance]:
    succ: dict[str, set[str]] = defaultdict(set)
    for e in prerequisites:
        if e.pre in member_ids and e.post in member_ids:
            succ[e.pre].add(e.post)

    def dependents(node: str) -> int:
        seen: set[str] = set()
        todo = list(succ.get(node, ()))
        while todo:
            n = todo.pop()
            if n not in seen:
                seen.add(n)
                todo.extend(succ.get(n, ()))
        return len(seen - {node})

    deps = {m: dependents(m) for m in member_ids}
    max_deps = max(deps.values(), default=0) or 1
    max_docs = max((doc_counts.get(m, 0) for m in member_ids), default=0)
    out = []
    for m in member_ids:
        docs = doc_counts.get(m, 0)
        use = math.log1p(docs) / math.log1p(max_docs) if max_docs else 0.0
        score = W_FOUNDATION * deps[m] / max_deps + W_USE * use + W_LEAD * (m in lead)
        out.append(Importance(m, round(score, 4), deps[m], docs, source_counts.get(m, 0)))
    out.sort(key=lambda i: (-i.score, -i.doc_count, i.concept_id))
    return out

"""Scoring prerequisite candidates: combine the evidence, choose what the AI checks (PLAN.md Phase 5).

For an unordered pair {A, B} both directions are scored; "A → B" reads
"A must be understood before B". Each piece of evidence is a `Signal` with a
weight. Positive signals combine like independent votes (noisy-OR); negative
ones scale the result down. The stronger direction wins:

- confidence ≥ ACCEPT and clearly ahead of the other direction: accepted;
- confidence ≥ PENDING: pending, checked by the AI on first use (one batched
  small-model call, answer cached for good);
- below PENDING: no prerequisite link (the pair may still be `related_to`).

The weights were set by the evaluation in tests/eval (precision first: a wrong
"learn this first" costs the learner more than a missing one).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

from vectorscout.knowledge.graph.candidates import ConceptEvidence, pairs
from vectorscout.knowledge.graph.order import Edge, break_cycles
from vectorscout.storage.repos.graph import NewEdge, NewEvidence

ACCEPT = 0.6
PENDING = 0.35
MARGIN = 0.25  # the winning direction must lead the other by this much to be accepted without a check

# Measured on the gold set (tests/eval): a Wikidata statement plus a lead link is right about 3 times in 4;
# either alone about 1 time in 2 (statements) or 1 in 4 (lead links), so alone they wait for the AI check.
# RefD alone is right 1 time in 25 here (the links between bundled concepts are dense), so it only nudges.
STATEMENT_WEIGHTS = {"subclass_of": 0.5, "instance_of": 0.45, "based_on": 0.5, "uses": 0.45, "facet_of": 0.3}
PART_WEIGHT = 0.2  # "X part of Y" points either way (a component, or a subfield): leads decide
LEAD_WEIGHT = 0.4
LINK_WEIGHT = 0.05
REFD_WEIGHT = 0.12
REFD_FULL = 0.15  # a RefD score at or above this counts fully
REFD_MIN = 0.02  # below this, RefD says nothing
NEWER_PENALTY = 0.6  # pre was invented clearly after post: rarely a prerequisite
NEWER_YEARS = 3

KIND = {"subclass_of": "wikidata_subclass", "instance_of": "wikidata_instance", "part_of": "wikidata_part_of",
        "has_part": "wikidata_part_of", "based_on": "wikidata_based_on", "uses": "wikidata_uses",
        "facet_of": "wikidata_facet"}
PROPERTY_OF = {"subclass_of": "P279", "instance_of": "P31", "part_of": "P361", "has_part": "P527",
               "based_on": "P144", "uses": "P2283", "facet_of": "P1269"}

UrlOf = Callable[[str, str], str]  # (concept ID, "wikidata" | "wikipedia") → URL


@dataclass(frozen=True)
class Signal:
    kind: str
    detail: str
    weight: float  # negative: evidence against
    source_url: str


@dataclass
class Scored:
    pre: str
    post: str
    confidence: float
    status: str  # accepted | pending
    signals: list[Signal] = field(default_factory=list)


LinkedBy = Mapping[str, frozenset[str]]  # concept → the known concepts whose articles link to it


def linked_by(evidence: Mapping[str, ConceptEvidence]) -> dict[str, frozenset[str]]:
    index: dict[str, set[str]] = {}
    for ev in evidence.values():
        for target in ev.links:
            index.setdefault(target, set()).add(ev.id)
    return {k: frozenset(v) for k, v in index.items()}


def wlm(a: str, b: str, index: LinkedBy, total: int) -> float:
    """Wikipedia Link-based Measure (Milne & Witten, 2008): 0–1, how much the articles linking to A and to B
    overlap, over `total` articles (here the bundled concepts, so it only ranks; it is weak on its own)."""
    in_a, in_b = index.get(a, frozenset()), index.get(b, frozenset())
    common = len(in_a & in_b)
    if not common or total <= min(len(in_a), len(in_b)):
        return 0.0
    big, small = max(len(in_a), len(in_b)), min(len(in_a), len(in_b))
    return max(0.0, 1 - (math.log(big) - math.log(common)) / (math.log(total) - math.log(small)))


def refd(a: ConceptEvidence, b: ConceptEvidence, evidence: Mapping[str, ConceptEvidence],
         index: LinkedBy | None = None) -> float:
    """RefD (Liang et al., 2015), equal weights: > 0 means B is a prerequisite of A.

    The share of A's linked concepts that refer to B, minus the share of B's linked concepts that refer to A.
    """
    index = linked_by(evidence) if index is None else index

    def share(src: ConceptEvidence, target: str) -> float:
        refs = (src.links - {target}) & evidence.keys()
        if not refs:
            return 0.0
        return len(refs & index.get(target, frozenset())) / len(refs)

    return share(a, b.id) - share(b, a.id)


def signals(pre: ConceptEvidence, post: ConceptEvidence, evidence: Mapping[str, ConceptEvidence],
            url: UrlOf, index: LinkedBy | None = None) -> list[Signal]:
    """Evidence that `pre` must be understood before `post`."""
    out: list[Signal] = []
    for relation, weight in STATEMENT_WEIGHTS.items():
        if pre.id in post.targets(relation):
            out.append(Signal(KIND[relation], f"{post.id} {PROPERTY_OF[relation]} {pre.id}", weight,
                              url(post.id, "wikidata")))
    if post.id in pre.targets("part_of"):
        out.append(Signal("wikidata_part_of", f"{pre.id} P361 {post.id}", PART_WEIGHT, url(pre.id, "wikidata")))
    if pre.id in post.targets("has_part"):
        out.append(Signal("wikidata_part_of", f"{post.id} P527 {pre.id}", PART_WEIGHT, url(post.id, "wikidata")))
    if pre.id in post.lead:
        out.append(Signal("wikipedia_lead_link", f"{post.id} lead links {pre.id}", LEAD_WEIGHT,
                          url(post.id, "wikipedia")))
    elif pre.id in post.links:
        out.append(Signal("wikipedia_link", f"{post.id} links {pre.id}", LINK_WEIGHT, url(post.id, "wikipedia")))
    score = refd(post, pre, evidence, index)
    if abs(score) >= REFD_MIN:
        weight = REFD_WEIGHT * min(1.0, abs(score) / REFD_FULL)
        out.append(Signal("refd", f"RefD({post.id}, {pre.id}) = {score:+.3f}", weight if score > 0 else -weight,
                          url(post.id, "wikipedia")))
    if pre.year is not None and post.year is not None and pre.year > post.year + NEWER_YEARS:
        out.append(Signal("date_order", f"{pre.id} ({pre.year}) is newer than {post.id} ({post.year})",
                          -NEWER_PENALTY, url(pre.id, "wikidata")))
    return out


def confidence(sigs: list[Signal]) -> float:
    keep = 1.0
    for s in sigs:
        if s.weight > 0:
            keep *= 1.0 - min(s.weight, 0.99)
    value = 1.0 - keep
    for s in sigs:
        if s.weight < 0:
            value *= 1.0 + max(s.weight, -0.99)
    return round(max(0.0, min(1.0, value)), 4)


def score_pair(a: ConceptEvidence, b: ConceptEvidence, evidence: Mapping[str, ConceptEvidence],
               url: UrlOf, kinds: set[str] | None = None, index: LinkedBy | None = None) -> Scored | None:
    """The prerequisite link between a and b, if any (accepted or pending).

    `kinds` limits the evidence used (the evaluation scores each source alone)."""
    index = linked_by(evidence) if index is None else index
    ab, ba = signals(a, b, evidence, url, index), signals(b, a, evidence, url, index)
    if kinds is not None:
        ab, ba = [s for s in ab if s.kind in kinds], [s for s in ba if s.kind in kinds]
    c_ab, c_ba = confidence(ab), confidence(ba)
    if c_ab >= c_ba:
        pre, post, conf, other, sigs = a.id, b.id, c_ab, c_ba, ab
    else:
        pre, post, conf, other, sigs = b.id, a.id, c_ba, c_ab, ba
    if conf < PENDING:
        return None
    status = "accepted" if conf >= ACCEPT and conf - other >= MARGIN else "pending"
    return Scored(pre, post, conf, status, [s for s in sigs if s.weight != 0])


# -- every link for a set of concepts ------------------------------------------------------

HIERARCHY = {"subclass_of": "subclass_of", "instance_of": "subclass_of", "part_of": "part_of"}
# Related without AI: pairs whose articles link each other, only each concept's 2 closest by WLM (kept if
# either side ranks the other). Measured on tests/eval/gold/related.json with the concepts that build on it:
# every mutual link (74 a concept) P 0.05 R 0.63; top 2 P 0.25 R 0.20 (top 3 and 5 and "both sides" no better).
# Weak either way: the AI proposals (P 0.74 for related) replace these for any concept they cover.
RELATED_PER_CONCEPT = 2
SCORING_VERSION = 2  # bump when a rule here changes: stored graphs are rebuilt from the bundle


def build_edges(evidence: Mapping[str, ConceptEvidence], url: UrlOf, only: Iterable[str] | None = None
                ) -> list[NewEdge]:
    """Prerequisite links (accepted or pending), hierarchy links and `related_to` links, with their evidence.

    Accepted prerequisite links that close a cycle are made pending (the weakest of each cycle)."""
    wanted = set(only) if only is not None else None
    index = linked_by(evidence)
    edges: list[NewEdge] = []
    mutual: dict[str, list[tuple[float, str]]] = {}
    for a, b in sorted(pairs(evidence, wanted)):
        ea, eb = evidence[a], evidence[b]
        scored = score_pair(ea, eb, evidence, url, index=index)
        if scored is not None:
            edges.append(NewEdge(scored.pre, scored.post, "prerequisite_of", scored.confidence, scored.status,
                                 "structure" if scored.status == "accepted" else None,
                                 [NewEvidence(s.kind, s.detail, s.weight, s.source_url) for s in scored.signals]))
        elif a in eb.links and b in ea.links:  # each article links the other: maybe related
            score = wlm(a, b, index, len(evidence))
            mutual.setdefault(a, []).append((score, b))
            mutual.setdefault(b, []).append((score, a))
    edges += _related(mutual, wanted, url)
    for ev in evidence.values():
        if wanted is not None and ev.id not in wanted and not any(
                t in wanted for r in ("subclass_of", "instance_of", "part_of", "has_part") for t in ev.targets(r)):
            continue
        for relation, type_ in HIERARCHY.items():
            for target in ev.targets(relation):
                if target in evidence:
                    edges.append(_structural(ev.id, target, type_, relation, url))
        for part in ev.targets("has_part"):
            if part in evidence:
                edges.append(_structural(part, ev.id, "part_of", "has_part", url, stated_by=ev.id))
    return _break_cycles(_dedupe(edges))


def _related(mutual: Mapping[str, list[tuple[float, str]]], wanted: set[str] | None, url: UrlOf) -> list[NewEdge]:
    """Each concept's closest mutually linked concepts (by WLM) become `related_to` links, stored once per pair."""
    best: dict[tuple[str, str], float] = {}
    for concept, scored in mutual.items():
        if wanted is not None and concept not in wanted:
            continue
        for score, other in sorted(scored, key=lambda s: (-s[0], s[1]))[:RELATED_PER_CONCEPT]:
            best[tuple(sorted((concept, other)))] = score
    return [NewEdge(a, b, "related_to", round(min(max(score, 0.05), 1.0), 3), "accepted", "structure",
                    [NewEvidence("wikipedia_link", f"{a} and {b} link each other; link overlap {score:.2f}", 0.0,
                                 url(a, "wikipedia"))])
            for (a, b), score in sorted(best.items())]


def _structural(child: str, parent: str, type_: str, relation: str, url: UrlOf, stated_by: str | None = None
                ) -> NewEdge:
    owner = stated_by or child
    other = child if stated_by else parent
    return NewEdge(child, parent, type_, 1.0, "accepted", "structure",
                   [NewEvidence(KIND[relation], f"{owner} {PROPERTY_OF[relation]} {other}", 1.0,
                                url(owner, "wikidata"))])


def _dedupe(edges: list[NewEdge]) -> list[NewEdge]:
    seen: dict[tuple[str, str, str], NewEdge] = {}
    for e in edges:
        key = (e.from_concept, e.to_concept, e.type)
        if key in seen:
            have = {(x.kind, x.detail) for x in seen[key].evidence}
            seen[key].evidence += [x for x in e.evidence if (x.kind, x.detail) not in have]
        else:
            seen[key] = e
    return list(seen.values())


def _break_cycles(edges: list[NewEdge]) -> list[NewEdge]:
    accepted = {(e.from_concept, e.to_concept): e for e in edges
                if e.type == "prerequisite_of" and e.status == "accepted"}
    _, dropped = break_cycles(Edge(p, q, e.confidence) for (p, q), e in accepted.items())
    for d in dropped:
        edge = accepted[(d.pre, d.post)]
        edge.status, edge.verified_by = "pending", None
    return edges

"""ConceptGraph: the stored prerequisite graph, reached through `KnowledgeAPI.graph` (docs/API_FLOW.md §3.2).

- The bundled evidence (data/graph.json.gz) is scored and installed on first
  use, and again when a newer bundle ships; links the AI or the user decided
  are kept across upgrades.
- A concept outside the bundle is built from fetched evidence once
  (`add_live_evidence`); the fetching is the workflow's job.
- Reads are pure SQL plus a small in-memory pass for the learning order.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from vectorscout.knowledge.concepts import ConceptIndex
from vectorscout.knowledge.dictionary import WIKIDATA_URL
from vectorscout.knowledge.graph import candidates, importance, order, scoring
from vectorscout.knowledge.graph.candidates import ConceptEvidence
from vectorscout.storage.db import Database
from vectorscout.storage.repos import app_state
from vectorscout.storage.repos import concepts as concept_repo
from vectorscout.storage.repos import graph as repo
from vectorscout.storage.repos.concepts import ConceptRow
from vectorscout.storage.repos.graph import EdgeRow, NewEvidence

GRAPH_KEY = "graph_bundle_version"
DEFAULT_DEPTH = 2
PREREQUISITE_CHECK = "prerequisite_check"
LINK_ORIGINS = ("label", "wikipedia_redirect")


@dataclass
class PrereqGraph:
    """A concept and its accepted prerequisites up to a depth, in learning order."""

    target: ConceptRow
    concepts: dict[str, ConceptRow]
    edges: list[EdgeRow]  # accepted prerequisite links, cycles removed
    order: list[str]  # foundations first, the target last
    depth: dict[str, int]  # links from each concept up to the target
    pending: int = 0  # uncertain links not yet checked
    evidence: dict[int, list[NewEvidence]] = field(default_factory=dict)

    def prerequisites_of(self, concept_id: str) -> list[str]:
        return [e.from_concept for e in self.edges if e.to_concept == concept_id]


@dataclass(frozen=True)
class PendingPair:
    edge_id: int
    pre: ConceptRow
    post: ConceptRow
    key: str  # cache key: the same question is never asked twice


class ConceptGraph:
    def __init__(self, db: Database, concepts: ConceptIndex) -> None:
        self.db = db
        self.concepts = concepts
        self._installed = False
        self._bundle: dict[str, ConceptEvidence] | None = None

    @property
    def conn(self):
        return self.db.conn

    # -- installing ------------------------------------------------------------------------

    def bundle(self) -> dict[str, ConceptEvidence]:
        if self._bundle is None:
            _, self._bundle = candidates.load_bundle()
        return self._bundle

    def ensure(self) -> int:
        """Install the bundled graph on first use or when a newer bundle ships; returns links added."""
        if self._installed:
            return 0
        self.concepts.ensure_seed()
        version, evidence = candidates.load_bundle()
        self._bundle = evidence
        added = 0
        stored = app_state.get(self.conn, GRAPH_KEY)
        if stored is None or stored < version:
            known = set(self.concepts.get_many(evidence))
            evidence = {k: v for k, v in evidence.items() if k in known}
            edges = scoring.build_edges(evidence, self._url_function(evidence))
            added = repo.install(self.conn, edges, keep=repo.built_concepts(self.conn))
            app_state.put(self.conn, GRAPH_KEY, version)
        self._installed = True
        return added

    def _url_function(self, ids: Iterable[str]) -> scoring.UrlOf:
        rows = self.concepts.get_many(ids)

        def url(concept_id: str, kind: str) -> str:
            row = rows.get(concept_id)
            if kind == "wikipedia" and row is not None and row.wikipedia_url:
                return row.wikipedia_url
            return (row.wikidata_url if row is not None and row.wikidata_url else None) or WIKIDATA_URL + concept_id

        return url

    # -- concepts outside the bundle ---------------------------------------------------------

    def needs_build(self, concept_id: str) -> bool:
        """A canonical Wikidata concept the bundle does not cover and that was never built."""
        self.ensure()
        row = self.concepts.get(concept_id)
        if row is None or row.status != "canonical" or not concept_id.startswith("Q"):
            return False
        return concept_id not in self.bundle() and repo.build(self.conn, concept_id) is None

    def link_names(self) -> tuple[dict[str, str], dict[str, list[str]]]:
        """(link title → concept, concept → every name to look for in a lead), over every known concept.

        Link titles are article titles, labels and redirects (as in scripts/build_graph.py)."""
        link: dict[str, list[str]] = {}
        names: dict[str, list[str]] = {}
        for alias in concept_repo.all_aliases(self.conn):
            names.setdefault(alias.concept_id, []).append(alias.alias)
            if alias.origin in LINK_ORIGINS:
                link.setdefault(alias.concept_id, []).append(alias.alias)
        for row in self.concepts.get_many(names).values():
            if row.wikipedia_url:
                title = row.wikipedia_url.rsplit("/", 1)[1].replace("_", " ")
                link.setdefault(row.id, []).append(title)
                names[row.id].append(title)
        return candidates.link_targets(link), names

    def add_live_evidence(self, concept_id: str, entity: dict | None, link_titles: Sequence[str], intro: str,
                          depth: int = DEFAULT_DEPTH) -> int:
        """Score a concept's fetched evidence against the bundle and store its links; returns links added."""
        self.ensure()
        targets, names = self.link_names()
        evidence = dict(self.bundle())
        known = set(self.concepts.get_many([*evidence, concept_id]))
        evidence = {k: v for k, v in evidence.items() if k in known}
        claims, year = candidates.claims_from_entity(entity or {"id": concept_id}, known)
        links, lead = candidates.map_links(concept_id, link_titles, intro, targets, names)
        evidence[concept_id] = ConceptEvidence(concept_id, claims, year, links & known, lead & known)
        edges = scoring.build_edges(evidence, self._url_function(evidence), only={concept_id})
        added = repo.add_edges(self.conn, edges)
        repo.save_build(self.conn, concept_id, "built", depth)
        return added

    def mark_failed(self, concept_id: str, depth: int = DEFAULT_DEPTH) -> None:
        repo.save_build(self.conn, concept_id, "failed", depth)

    # -- reading ---------------------------------------------------------------------------

    def prerequisites(self, concept_id: str, depth: int = DEFAULT_DEPTH, with_evidence: bool = False
                      ) -> PrereqGraph | None:
        self.ensure()
        target = self.concepts.get(concept_id)
        if target is None:
            return None
        rows = repo.prerequisite_edges(self.conn, concept_id, depth)
        kept, _ = order.break_cycles(order.Edge(e.from_concept, e.to_concept, e.confidence) for e in rows)
        kept_keys = {(e.pre, e.post) for e in kept}
        edges = [e for e in rows if (e.from_concept, e.to_concept) in kept_keys]
        levels = order.depths(concept_id, kept)
        edges = [e for e in edges if e.to_concept in levels and e.from_concept in levels]
        ids = {concept_id, *levels}
        pending = repo.prerequisite_edges(self.conn, concept_id, depth, ("accepted", "pending"))
        graph = PrereqGraph(
            target=target, concepts=self.concepts.get_many(ids), edges=edges,
            order=order.learning_order(concept_id, [order.Edge(e.from_concept, e.to_concept, e.confidence)
                                                    for e in edges]),
            depth=levels, pending=sum(1 for e in pending if e.status == "pending"),
        )
        if with_evidence:
            graph.evidence = repo.evidence(self.conn, [e.id for e in edges])
        return graph

    def learning_order(self, graph: PrereqGraph) -> list[ConceptRow]:
        return [graph.concepts[c] for c in graph.order if c in graph.concepts]

    def evidence(self, edge_ids: Sequence[int]) -> dict[int, list[NewEvidence]]:
        return repo.evidence(self.conn, list(edge_ids))

    def relations(self, concept_id: str) -> dict[str, list[str]]:
        """Neighbours by kind, for `jargon`: prerequisites, parts (narrower or component), related."""
        self.ensure()
        rows = repo.edges_touching(self.conn, concept_id, ("prerequisite_of", "subclass_of", "part_of",
                                                           "related_to"))
        out: dict[str, list[str]] = {"prerequisites": [], "parts": [], "related": []}
        for e in sorted(rows, key=lambda e: -e.confidence):
            other = e.from_concept if e.to_concept == concept_id else e.to_concept
            if e.type == "prerequisite_of" and e.to_concept == concept_id:
                out["prerequisites"].append(other)
            elif e.type in ("subclass_of", "part_of") and e.to_concept == concept_id:
                out["parts"].append(other)
            elif e.type == "related_to" or (e.type == "prerequisite_of" and e.from_concept == concept_id):
                out["related"].append(other)
        for kind in out:
            out[kind] = list(dict.fromkeys(out[kind]))
        return out

    # -- checking uncertain links --------------------------------------------------------------

    def pending_pairs(self, concept_id: str, depth: int = DEFAULT_DEPTH) -> list[PendingPair]:
        """Uncertain links into the concept or into its accepted prerequisites (within the depth), closest
        first. Checking level by level keeps the questions to links that could be shown."""
        self.ensure()
        accepted = repo.prerequisite_edges(self.conn, concept_id, depth)
        levels = order.depths(concept_id, [order.Edge(e.from_concept, e.to_concept, e.confidence) for e in accepted])
        reach = [c for c, d in levels.items() if d < depth]
        rows = repo.pending_into(self.conn, reach)
        rows.sort(key=lambda e: (levels.get(e.to_concept, depth), -e.confidence, e.id))
        concepts = self.concepts.get_many({c for e in rows for c in (e.from_concept, e.to_concept)})
        out = []
        for e in rows:
            if e.from_concept in concepts and e.to_concept in concepts:
                out.append(PendingPair(e.id, concepts[e.from_concept], concepts[e.to_concept],
                                       pair_key(e.from_concept, e.to_concept)))
        return out

    def cached_check(self, key: str) -> dict | None:
        return concept_repo.decision(self.conn, PREREQUISITE_CHECK, key)

    def apply_check(self, pair: PendingPair, first: str | None, model: str, *, remember: bool = True) -> None:
        """Record the answer: `first` is the concept to learn first, or None when neither needs the other."""
        if remember:
            concept_repo.save_decisions(self.conn, PREREQUISITE_CHECK, {pair.key: {"first": first}}, model)
        reverse = first == pair.post.id
        answer = (f"{pair.pre.id if not reverse else pair.post.id} before "
                  f"{pair.post.id if not reverse else pair.pre.id}") if first else "neither needs the other"
        repo.decide(self.conn, pair.edge_id, reverse=reverse, accept=first is not None, verified_by="ai_check",
                    note=NewEvidence("ai_check", answer, 1.0 if first else -1.0, f"ai:{model}"))

    # -- importance (for `core`) -----------------------------------------------------------------

    def core_concepts(self, domain_id: str, n: int = 6) -> list[importance.Importance]:
        """The most important concepts of a domain, computed without AI and stored."""
        self.ensure()
        hierarchy = [(e.from_concept, e.to_concept) for t in ("subclass_of", "part_of")
                     for e in repo.edges_of_type(self.conn, t)]
        bundle = self.bundle()
        evidence = bundle.get(domain_id)
        if evidence is not None:  # concepts whose own lead names the domain and that build on it (RefD > 0)
            index = scoring.linked_by(bundle)
            linked = {c.id for c in bundle.values()
                      if domain_id in c.lead and scoring.refd(c, evidence, bundle, index) > 0}
        else:
            linked = {e.to_concept for e in repo.edges_touching(self.conn, domain_id, ("prerequisite_of",))
                      if e.from_concept == domain_id}  # concepts that build on it
        near = repo.prerequisite_edges(self.conn, domain_id, 1, ("accepted", "pending"))
        foundations = {e.from_concept for e in near}
        member_ids = importance.members(domain_id, hierarchy, linked) - foundations
        if not member_ids:
            return []
        counts = repo.usage_counts(self.conn, sorted(member_ids))
        prereqs = [order.Edge(e.from_concept, e.to_concept, e.confidence)
                   for e in repo.edges_of_type(self.conn, "prerequisite_of")]
        ranked = importance.rank(domain_id, member_ids, prereqs, set(evidence.lead) if evidence else set(),
                                 {k: v[0] for k, v in counts.items()}, {k: v[1] for k, v in counts.items()})
        repo.save_importance(self.conn, domain_id, [(i.concept_id, i.score, i.doc_count, i.source_count)
                                                    for i in ranked])
        return ranked[:n]

    def stored_importance(self, domain_id: str) -> list[repo.ImportanceRow]:
        return repo.importance(self.conn, domain_id)


def pair_key(a: str, b: str) -> str:
    return hashlib.sha256("|".join(sorted((a, b))).encode()).hexdigest()

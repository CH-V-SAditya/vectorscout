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
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from vectorscout.knowledge.concepts import ConceptIndex
from vectorscout.knowledge.dictionary import WIKIDATA_URL, normalize
from vectorscout.knowledge.graph import candidates, importance, order, scoring
from vectorscout.knowledge.graph.candidates import ConceptEvidence
from vectorscout.storage.db import Database
from vectorscout.storage.repos import app_state
from vectorscout.storage.repos import concepts as concept_repo
from vectorscout.storage.repos import graph as repo
from vectorscout.storage.repos.concepts import ConceptRow
from vectorscout.storage.repos.graph import EdgeRow, NewEvidence

GRAPH_KEY = "graph_bundle_version"
_QUALIFIER = re.compile(r"\s*\([^)]*\)\s*$")
DEFAULT_DEPTH = 2
PREREQUISITE_CHECK = "prerequisite_check"
CONCEPT_LINKS = "concept_links"
PROPOSAL_CONFIDENCE = 0.6  # a prerequisite only the model named (measured in tests/eval)
SECOND_RESEARCH, SECOND_STRUCTURE = "research", "structure"  # what confirms a model's link
AI_KINDS = frozenset({"ai_proposal", "ai_research", "ai_check"})  # every other evidence kind is structural
RELATED_PROPOSAL_CONFIDENCE = 0.7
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
    confirmed: set[int] = field(default_factory=set)  # edge IDs backed by the model and a second source
    suggested: int = 0  # accepted links left out because they are not confirmed (confirmed-only view)

    def prerequisites_of(self, concept_id: str) -> list[str]:
        return [e.from_concept for e in self.edges if e.to_concept == concept_id]


@dataclass
class Proposal:
    """The model's links for one concept, with names already resolved to concept IDs (Phase 5b)."""

    concept_id: str
    known: bool
    foundations: list[tuple[str, str, str]] = field(default_factory=list)  # (concept, why, source URL)
    related: list[tuple[str, str, str, str]] = field(default_factory=list)  # (concept, relation, why, URL)
    unresolved: list[tuple[str, str]] = field(default_factory=list)  # (name, "foundation" | "related") not placed

    def to_json(self) -> dict:
        return {"known": self.known, "foundations": self.foundations, "related": self.related,
                "unresolved": self.unresolved}

    @classmethod
    def from_json(cls, concept_id: str, data: dict) -> Proposal:
        return cls(concept_id, bool(data.get("known")), [tuple(f) for f in data.get("foundations", [])],
                   [tuple(r) for r in data.get("related", [])], [tuple(u) for u in data.get("unresolved", [])])


@dataclass
class ProposalResult:
    agreed: int = 0  # structure had the same link
    added: int = 0  # new links only the model named
    reversed: int = 0  # structure had the opposite direction: the model's direction wins
    related: int = 0
    hidden: int = 0  # structural related links the model did not name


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
        self._titles: dict[str, str] | None = None  # article titles and redirects → concept, for proposals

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
        version = f"{version}/s{scoring.SCORING_VERSION}"  # a new bundle or new scoring rules: install again
        if stored != version:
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

    def prerequisites(self, concept_id: str, depth: int = DEFAULT_DEPTH, with_evidence: bool = False, *,
                      confirmed_only: bool = False, second: str = SECOND_RESEARCH) -> PrereqGraph | None:
        """Accepted prerequisites up to `depth`. `confirmed_only` keeps the links the model and a second source
        agree on (`second`: Tavily research, or structure when search is off; PLAN.md Phase 5b step 6)."""
        self.ensure()
        target = self.concepts.get(concept_id)
        if target is None:
            return None
        every = repo.prerequisite_edges(self.conn, concept_id, depth)
        kinds = repo.evidence_kinds(self.conn, [e.id for e in every])
        confirmed = {e.id for e in every if is_confirmed(kinds[e.id], e.verified_by, second)}
        rows = [e for e in every if e.id in confirmed] if confirmed_only else every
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
            confirmed={e.id for e in edges if e.id in confirmed},
            suggested=len(every) - len(rows),
        )
        if with_evidence:
            graph.evidence = repo.evidence(self.conn, [e.id for e in edges])
        return graph

    def foundations_among(self, ids: Sequence[str], depth: int = DEFAULT_DEPTH + 1) -> list[tuple[str, str]]:
        """(a, b) for every pair of these concepts where a is a foundation of b within `depth` accepted links
        (for `doc`: foundations-first study notes and the session's concept map)."""
        self.ensure()
        wanted = set(ids)
        pairs: set[tuple[str, str]] = set()
        for cid in wanted:
            into: dict[str, set[str]] = {}
            for e in repo.prerequisite_edges(self.conn, cid, depth):
                into.setdefault(e.to_concept, set()).add(e.from_concept)
            seen, todo = set(), [cid]
            while todo:
                for pre in into.get(todo.pop(), ()):
                    if pre not in seen:
                        seen.add(pre)
                        todo.append(pre)
            pairs.update((pre, cid) for pre in seen & wanted if pre != cid)
        return sorted(pairs)

    def learning_order(self, graph: PrereqGraph) -> list[ConceptRow]:
        return [graph.concepts[c] for c in graph.order if c in graph.concepts]

    def evidence(self, edge_ids: Sequence[int]) -> dict[int, list[NewEvidence]]:
        return repo.evidence(self.conn, list(edge_ids))

    def relations(self, concept_id: str) -> dict[str, list[str]]:
        """Neighbours by kind, for `jargon`: prerequisites, parts (narrower or component), related."""
        return {kind: list(found) for kind, found in self.relation_edges(concept_id).items()}

    def relation_edges(self, concept_id: str) -> dict[str, dict[str, int]]:
        """Like `relations`, with the ID of the strongest link to each neighbour (to read its evidence)."""
        self.ensure()
        rows = repo.edges_touching(self.conn, concept_id, ("prerequisite_of", "subclass_of", "part_of",
                                                           "related_to"))
        out: dict[str, dict[str, int]] = {"prerequisites": {}, "parts": {}, "related": {}}
        for e in sorted(rows, key=lambda e: -e.confidence):
            other = e.from_concept if e.to_concept == concept_id else e.to_concept
            if e.type == "prerequisite_of" and e.to_concept == concept_id:
                kind = "prerequisites"
            elif e.type in ("subclass_of", "part_of") and e.to_concept == concept_id:
                kind = "parts"
            elif e.type == "related_to" or (e.type == "prerequisite_of" and e.from_concept == concept_id):
                kind = "related"
            else:
                continue
            out[kind].setdefault(other, e.id)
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

    # -- AI-proposed links (Phase 5b) --------------------------------------------------------------

    def cached_proposal(self, concept_id: str, template: str, version: int) -> Proposal | None:
        """The stored answer of the `links` (or `links_sourced`) template for a concept, if any."""
        data = concept_repo.decision(self.conn, CONCEPT_LINKS, links_key(concept_id, template, version))
        return Proposal.from_json(concept_id, data) if data is not None else None

    def remember_proposal(self, proposal: Proposal, template: str, version: int, model: str) -> None:
        key = links_key(proposal.concept_id, template, version)
        concept_repo.save_decisions(self.conn, CONCEPT_LINKS, {key: proposal.to_json()}, model)

    def resolve_name(self, name: str, exclude: str) -> str | None:
        """A proposed name → a concept ID, without network: an article title or redirect, then the dictionary
        (exact, singular, close spelling); each also without a bracketed qualifier, as in "Transformer (deep
        learning architecture)". An ambiguous name goes to the one candidate in the graph, if there is one."""
        if self._titles is None:
            self._titles = self.link_names()[0]
        bare = _QUALIFIER.sub("", name).strip()
        for form in dict.fromkeys((name, bare)):
            cid = self._titles.get(normalize(form))
            if cid is None:
                res = self.concepts.resolve(form)
                if res.concept is not None:
                    cid = res.concept.id
                else:
                    in_graph = [c.id for c in res.candidates if c.id in self.bundle() and c.id != exclude]
                    cid = in_graph[0] if len(in_graph) == 1 else None
            if cid is not None:
                return cid if cid != exclude else None
        return None

    def _kinds(self, edge_id: int) -> set[str]:
        return repo.evidence_kinds(self.conn, [edge_id])[edge_id]

    def apply_proposal(self, proposal: Proposal, source: str, *, kind: str = "ai_proposal",
                       alone: str = "accepted") -> ProposalResult:
        """Combine the model's links with structure (PLAN.md Phase 5b). Links decided by the check or the user
        are never overruled. `alone` is the status of a prerequisite only the model named."""
        self.ensure()
        out = ProposalResult()
        target = proposal.concept_id
        for pre, why, url in proposal.foundations:
            note = NewEvidence(kind, f"{pre} before {target}: {why}", 1.0, url or source)
            fwd = repo.edge(self.conn, pre, target, "prerequisite_of")
            rev = repo.edge(self.conn, target, pre, "prerequisite_of")
            if fwd is not None:
                if _open(fwd):
                    repo.confirm(self.conn, fwd.id, "ai_proposal", note)
                    out.agreed += 1
                elif fwd.status == "accepted" and kind not in self._kinds(fwd.id):
                    repo.note(self.conn, fwd.id, note)  # a second AI source agrees: what makes a link confirmed
                    out.agreed += 1
            elif rev is not None:
                if _open(rev):  # structure guessed the other way: the model decides
                    repo.decide(self.conn, rev.id, reverse=True, accept=True, verified_by="ai_proposal", note=note)
                    out.reversed += 1
            else:
                status = alone if alone == "accepted" else "pending"
                added = repo.insert(self.conn, repo.NewEdge(
                    pre, target, "prerequisite_of", PROPOSAL_CONFIDENCE, status,
                    "ai_proposal" if status == "accepted" else None, [note]))
                out.added += added is not None
        for other, relation, why, url in proposal.related:
            note = NewEvidence(kind, f"{other} {relation} {target}: {why}", 0.5, url or source)
            links = repo.linked(self.conn, target, other)
            for guess in [e for e in links if e.type == "prerequisite_of" and e.status == "pending"]:
                # the model calls them related, not one before the other: settles structure's uncertain guess
                repo.decide(self.conn, guess.id, reverse=False, accept=False, verified_by="ai_proposal", note=note)
                links.remove(guess)
            same = [e for e in links if e.type == "related_to"]
            if same:
                if _open(same[0]):
                    repo.confirm(self.conn, same[0].id, "ai_proposal", note)
                    out.related += 1
            elif not [e for e in links if e.status != "rejected"]:
                a, b = sorted((target, other))
                out.related += repo.insert(self.conn, repo.NewEdge(
                    a, b, "related_to", RELATED_PROPOSAL_CONFIDENCE, "accepted", "ai_proposal", [note])) is not None
        if proposal.known:  # structure's related guesses the model did not name are hidden, as for prerequisites
            named = {c for c, *_ in proposal.foundations} | {c for c, *_ in proposal.related}
            for e in repo.edges_touching(self.conn, target, ("related_to",)):
                other = e.from_concept if e.to_concept == target else e.to_concept
                if e.verified_by == "structure" and other not in named:
                    repo.decide(self.conn, e.id, reverse=False, accept=False, verified_by="ai_proposal",
                                note=NewEvidence(kind, f"{other} not named as related to {target}", -0.5, source))
                    out.hidden += 1
        return out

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


def is_confirmed(kinds: set[str], verified_by: str | None, second: str = SECOND_RESEARCH) -> bool:
    """The model's own proposal and a second, independent source name the link (measured on the gold set:
    model + Tavily research 0.93–0.96 precise, model + structure 0.90; the model alone 0.76). A link the user
    added or kept is confirmed by them."""
    if verified_by == "user":
        return True
    if "ai_proposal" not in kinds:
        return False
    if second == SECOND_RESEARCH:
        return "ai_research" in kinds
    return bool(kinds - AI_KINDS)


def _open(edge: EdgeRow) -> bool:
    """A link a foundation answer may settle: structure's guess, or one only a "related" answer rejected (naming
    a foundation is the more specific answer). Links the check or the user decided are final."""
    return edge.verified_by in (None, "structure") or (edge.verified_by == "ai_proposal" and edge.status == "rejected")


def links_key(concept_id: str, template: str, version: int) -> str:
    return hashlib.sha256(f"{concept_id}|{template}|v{version}".encode()).hexdigest()


def pair_key(a: str, b: str) -> str:
    return hashlib.sha256("|".join(sorted((a, b))).encode()).hexdigest()

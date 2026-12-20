"""Prerequisite candidates: the raw evidence about each concept, and the pairs worth scoring (PLAN.md Phase 5).

Evidence per concept (no AI, no article text):

- Wikidata statements pointing at another known concept: subclass of,
  instance of, part of, has part, based on, uses, facet of; and the year it
  was invented or first described.
- Wikipedia: which known concepts its article links to, and which of those
  its lead section names (the lead says what a reader needs first).

The bundled concepts' evidence ships in `data/graph.json.gz` (built by
scripts/build_graph.py); a concept outside it gets the same evidence from a
live fetch (`ConceptEvidence` from `live_evidence`).
"""

from __future__ import annotations

import gzip
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from importlib import resources

from vectorscout.knowledge.dictionary import normalize

GRAPH_RESOURCE = "graph.json.gz"
# Wikidata property → relation name, for statements "this concept <relation> target".
PROPERTIES = {"P279": "subclass_of", "P31": "instance_of", "P361": "part_of", "P527": "has_part",
              "P144": "based_on", "P2283": "uses", "P1269": "facet_of"}
DATE_PROPERTIES = ("P575", "P571")  # time of discovery or invention; inception
MIN_NAME_CHARS = 3


@dataclass(frozen=True)
class ConceptEvidence:
    id: str
    claims: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # relation → target concept IDs
    year: int | None = None
    links: frozenset[str] = frozenset()  # known concepts its Wikipedia article links to
    lead: frozenset[str] = frozenset()  # ... and names in its lead section

    def targets(self, relation: str) -> tuple[str, ...]:
        return tuple(self.claims.get(relation, ()))


def load_bundle() -> tuple[str, dict[str, ConceptEvidence]]:
    """The bundled evidence (about 30 ms)."""
    data_file = resources.files("vectorscout.knowledge.data").joinpath(GRAPH_RESOURCE)
    with data_file.open("rb") as raw, gzip.open(raw, "rt", encoding="utf-8") as fh:
        payload = json.load(fh)
    return payload["version"], {c["id"]: from_json(c) for c in payload["concepts"]}


def from_json(c: dict) -> ConceptEvidence:
    return ConceptEvidence(id=c["id"], claims={k: tuple(v) for k, v in c.get("claims", {}).items()},
                           year=c.get("year"), links=frozenset(c.get("links", ())), lead=frozenset(c.get("lead", ())))


# -- turning fetched data into evidence (used by the build script and live builds) ------------


def link_targets(names: Mapping[str, Iterable[str]]) -> dict[str, str]:
    """Normalized name → concept ID for names that belong to exactly one concept (a shared name is ambiguous)."""
    owners: dict[str, set[str]] = {}
    for concept_id, concept_names in names.items():
        for name in concept_names:
            owners.setdefault(normalize(name), set()).add(concept_id)
    return {name: next(iter(ids)) for name, ids in owners.items() if len(ids) == 1 and name}


def map_links(concept_id: str, link_titles: Iterable[str], intro: str, targets: Mapping[str, str],
              names: Mapping[str, Iterable[str]]) -> tuple[frozenset[str], frozenset[str]]:
    """(known concepts the article links to, those its lead section names).

    `targets` maps link titles (article titles, labels, redirects); `names` holds every name of a concept,
    Wikidata aliases and acronyms included, to find it in the lead."""
    linked = {targets[n] for n in (normalize(t) for t in link_titles) if n in targets} - {concept_id}
    lead = {cid for cid in linked if any(_named(n, intro) for n in names.get(cid, ()) if len(n) >= MIN_NAME_CHARS)}
    return frozenset(linked), frozenset(lead)


def _named(name: str, text: str) -> bool:
    """Whole words, case ignored; a plural counts ("multilayer perceptrons (MLPs)")."""
    return re.search(rf"(?<!\w){re.escape(name)}(?:e?s)?(?!\w)", text, re.IGNORECASE) is not None


def claims_from_entity(entity: dict, known: set[str]) -> tuple[dict[str, tuple[str, ...]], int | None]:
    """Statements of one Wikidata entity (wbgetentities JSON) that point at known concepts, and its year."""
    own = entity.get("id")
    stated: dict[str, tuple[str, ...]] = {}
    for prop, relation in PROPERTIES.items():
        targets = set()
        for claim in entity.get("claims", {}).get(prop, []):
            if claim.get("rank") == "deprecated":
                continue
            value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
            if isinstance(value, dict) and value.get("id") in known and value["id"] != own:
                targets.add(value["id"])
        if targets:
            stated[relation] = tuple(sorted(targets))
    year = None
    for prop in DATE_PROPERTIES:
        for claim in entity.get("claims", {}).get(prop, []):
            value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
            if isinstance(value, dict) and re.match(r"[+-]\d{4}", value.get("time", "")):
                y = int(value["time"][:5])
                year = y if year is None else min(year, y)
    return stated, year


# -- which pairs to score --------------------------------------------------------------


def pairs(evidence: Mapping[str, ConceptEvidence], only: Iterable[str] | None = None) -> set[tuple[str, str]]:
    """Unordered concept pairs (sorted tuples) connected by any statement or link.

    With `only`, just the pairs touching those concepts (a live build)."""
    wanted = set(only) if only is not None else None
    out: set[tuple[str, str]] = set()
    for ev in evidence.values():
        others = set(ev.links)
        for targets in ev.claims.values():
            others.update(targets)
        for other in others:
            if other == ev.id or other not in evidence:
                continue
            if wanted is None or ev.id in wanted or other in wanted:
                out.add((min(ev.id, other), max(ev.id, other)))
    return out

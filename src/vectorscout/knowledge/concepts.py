"""ConceptIndex: the shared concept dictionary and name resolution (PLAN.md §6.1; DATABASE.md §7).

Concepts are shared by all paths. The bundled seed (Wikidata + Wikipedia
names for core AI, maths and ML terms) is loaded into the database once, and
grows as VectorScout meets new names: online lookups (canonical, with a
Wikidata ID) and provisional concepts found in sources.

Needs only the database: `recall` uses it without loading the embedding model.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from rapidfuzz import fuzz, process

from vectorscout.knowledge.dictionary import Dictionary, load_seed, normalize, slug
from vectorscout.knowledge.linking import singular
from vectorscout.storage.db import Database
from vectorscout.storage.repos import app_state
from vectorscout.storage.repos import concepts as repo
from vectorscout.storage.repos.concepts import ConceptRow, NewConcept

SEED_KEY = "concept_seed_version"
FUZZY_CUTOFF = 88  # rapidfuzz ratio; catches "retreival augmented generation", not "transformer" → "transformers"
FUZZY_MIN_CHARS = 5


@dataclass
class Resolution:
    """What a name means: one concept, several (ambiguous), or nothing known."""

    name: str
    concept: ConceptRow | None = None
    candidates: list[ConceptRow] = field(default_factory=list)
    method: str = "none"  # dictionary | fuzzy | ambiguous | none

    @property
    def found(self) -> bool:
        return self.concept is not None


class ConceptIndex:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._dictionary: Dictionary | None = None
        self._seeded = False

    @property
    def conn(self):
        return self.db.conn

    def ensure_seed(self) -> None:
        """Load the bundled dictionary on first use, and again when a newer seed ships."""
        if self._seeded:
            return
        version, concepts = load_seed()  # about 10 ms: 50 KB compressed
        stored = app_state.get(self.conn, SEED_KEY)
        if stored is None or stored < version:
            repo.insert_many(self.conn, concepts)
            app_state.put(self.conn, SEED_KEY, version)
            self._dictionary = None
        self._seeded = True

    def dictionary(self) -> Dictionary:
        """The matcher over every alias; rebuilt only when aliases were added (about 20 ms)."""
        self.ensure_seed()
        version = repo.dictionary_version(self.conn)
        if self._dictionary is None or self._dictionary.version != version:
            self._dictionary = Dictionary(repo.all_aliases(self.conn), version)
        return self._dictionary

    # -- reading ----------------------------------------------------------------------

    def get(self, concept_id: str) -> ConceptRow | None:
        return repo.get(self.conn, concept_id)

    def get_many(self, ids: Iterable[str]) -> dict[str, ConceptRow]:
        return repo.get_many(self.conn, ids)

    def aliases(self, concept_id: str) -> list[str]:
        return [a.alias for a in repo.aliases_of(self.conn, concept_id)]

    def count(self) -> int:
        self.ensure_seed()
        return repo.count(self.conn)

    def resolve(self, name: str, *, fuzzy: bool = True) -> Resolution:
        """Exact name (or its singular), then a close spelling. No network."""
        self.ensure_seed()
        norm = normalize(name)
        res = Resolution(name)
        if not norm:
            return res
        for form in dict.fromkeys((norm, singular(norm))):
            rows = repo.by_alias(self.conn, form)
            if rows:
                return self._pick(res, rows, "dictionary")
        if fuzzy and len(norm) >= FUZZY_MIN_CHARS:
            names = list(self.dictionary().by_norm)
            match = process.extractOne(norm, names, scorer=fuzz.ratio, score_cutoff=FUZZY_CUTOFF)
            if match:
                rows = repo.by_alias(self.conn, match[0]) or [
                    r for r in self.get_many(e.concept_id for e in self.dictionary().by_norm[match[0]]).values()]
                if rows:
                    return self._pick(res, rows, "fuzzy")
        return res

    def _pick(self, res: Resolution, rows: list[ConceptRow], method: str) -> Resolution:
        if len(rows) == 1:
            res.concept, res.method = rows[0], method
            return res
        # Several concepts share the name: the most mentioned one first; the caller decides.
        counts = repo.mention_counts(self.conn, [r.id for r in rows])
        res.candidates = sorted(rows, key=lambda r: (-counts.get(r.id, 0), r.status != "canonical", r.id))
        res.method = "ambiguous"
        return res

    # -- writing ----------------------------------------------------------------------

    def add(self, concepts: Iterable[NewConcept]) -> int:
        self.ensure_seed()
        return repo.insert_many(self.conn, concepts)

    def add_aliases(self, concept_id: str, names: Iterable[tuple[str, str]]) -> None:
        """(alias, origin) pairs."""
        repo.add_aliases(self.conn, concept_id, [(a, normalize(a), o) for a, o in names])

    def merge_provisional_into(self, concept: ConceptRow) -> list[str]:
        """Provisional concepts sharing a name with `concept` are the same thing: merge them into it."""
        merged = []
        for alias in repo.aliases_of(self.conn, concept.id):
            for other in repo.by_alias(self.conn, alias.alias_norm):
                if other.status == "provisional" and other.id != concept.id and other.id not in merged:
                    repo.merge(self.conn, other.id, concept.id)
                    merged.append(other.id)
        return merged


def provisional(label: str, origin: str, aliases: Iterable[tuple[str, str]], description: str | None = None
                ) -> NewConcept:
    """A concept found in sources but not (yet) in Wikidata: backed by its mentions."""
    return NewConcept(id=f"vs:{slug(label)}", label=label, description=description, status="provisional",
                      origin=origin, aliases=[(a, normalize(a), o) for a, o in aliases])

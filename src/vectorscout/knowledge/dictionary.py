"""The concept dictionary: alias normalization, the bundled seed, and fast matching in text.

Matching (no AI, no network):

- Aliases are normalized (lower case, hyphens and punctuation as spaces), and
  every alias is put in one Aho-Corasick automaton: one pass over a chunk
  finds every alias in it, whole words only.
- Acronyms and other mixed-case names ("CNN", "LoRA", "GPT-4", "PyTorch")
  must match with the same case, so "cnn" in a URL or "lora" in a word list
  does not count.
- Some aliases are ordinary English words that are also AI terms; they are
  never linked from text (`GENERIC`), only resolved when the user names them.
- A single word ("attention", "dropout", "Gemini") is a *weak* match: the
  linker keeps it only when the passage is clearly about AI (see linking.py).
"""

from __future__ import annotations

import gzip
import json
import re
import unicodedata
from dataclasses import dataclass, field
from importlib import resources

import ahocorasick

from vectorscout.storage.repos.concepts import AliasRow, NewConcept

SEED_RESOURCE = "concepts.json.gz"
WIKIDATA_URL = "https://www.wikidata.org/wiki/"
WIKIPEDIA_URL = "https://en.wikipedia.org/wiki/"
MIN_ALIAS_CHARS = 3  # shorter aliases match only as exact-case acronyms ("AI", "RL")

# Ordinary words that are also aliases: too common to mean the AI concept on their own.
GENERIC = frozenset([
    "accuracy", "accurate", "action", "actions", "activation", "agent", "agents", "array", "average", "benchmark",
    "benchmarking", "bias", "bot", "bots", "cache", "calculation", "cell", "cells", "chromosome", "clade",
    "cluster", "context", "corpus", "data", "dataset", "datasets", "decoder", "del", "delusion", "derivation",
    "distance", "distribution", "dog", "done", "encoder", "environment", "error", "errors", "evaluation",
    "expectation", "fable", "feature", "features", "filter", "filters", "float", "function", "functions", "gain",
    "generation", "genie", "genome", "graph", "graphs", "grounding", "head", "heads", "image", "images",
    "inaccuracy", "inference", "intelligence", "judgment", "kernel", "kernels", "label", "labels", "language",
    "languages", "layer", "layers", "learning", "logical", "loss", "mean", "memory", "metric", "metrics", "model",
    "models", "mythos", "network", "networks", "neuron", "neurons", "node", "nodes", "noise", "normal",
    "objective", "optimal", "optimization", "optimum", "parsing", "pattern", "patterns", "performance", "policy",
    "precision", "prediction", "predictions", "program", "recall", "representation", "representations",
    "retrieval", "robust", "sample", "samples", "sampling", "scale", "scaling", "score", "search", "signal",
    "signals", "solution", "solutions", "speech", "state", "states", "system", "task", "test", "testing", "tests",
    "text", "token", "tokens", "training", "transfer", "translation", "tree", "trees", "unit", "units", "value",
    "values", "video", "vision", "vocabulary", "weight", "weights", "window"
])

_PUNCT = re.compile(r"[^\w+#*]+")
_WORD_CHAR = re.compile(r"[\w+#*]")


def strip_accents(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch))


def normalize(text: str) -> str:
    """Matching form of a name: lower case, accents removed, punctuation and hyphens as single spaces."""
    text = strip_accents(text).lower().replace("_", " ")
    return " ".join(_PUNCT.sub(" ", text).split())


def case_form(text: str) -> str:
    """Like `normalize` but keeping case: how an exact-case alias is compared with the text."""
    return " ".join(_PUNCT.sub(" ", strip_accents(text).replace("_", " ")).split())


def is_exact_case(alias: str) -> bool:
    """Acronyms and mixed-case names: two or more capitals, or a capital after the first letter."""
    letters = [c for c in alias if c.isalpha()]
    caps = sum(c.isupper() for c in letters)
    return len(letters) > 0 and (caps >= 2 or any(c.isupper() for c in letters[1:])) and len(alias) <= 24


def slug(text: str) -> str:
    return normalize(text).replace(" ", "-")[:60]


@dataclass(frozen=True)
class Entry:
    concept_id: str
    alias: str
    origin: str
    exact_case: bool
    weak: bool  # one word that is not an acronym: needs an AI context


@dataclass
class Hit:
    start: int  # offsets in the original text
    end: int
    surface: str
    entries: list[Entry] = field(default_factory=list)

    @property
    def concept_ids(self) -> list[str]:
        return list(dict.fromkeys(e.concept_id for e in self.entries))

    @property
    def weak(self) -> bool:
        return all(e.weak for e in self.entries)


def _entry(row: AliasRow) -> Entry | None:
    norm = row.alias_norm
    exact = is_exact_case(row.alias)
    if norm in GENERIC:
        return None
    if len(norm.replace(" ", "")) < MIN_ALIAS_CHARS and not exact:
        return None
    if norm.isdigit():
        return None
    # One ordinary word, or a two-letter acronym ("BP": backpropagation or blood pressure), needs an AI context.
    weak = (" " not in norm and not exact) or (exact and len(norm.replace(" ", "")) <= 2)
    return Entry(row.concept_id, row.alias, row.origin, exact, weak)


class Dictionary:
    """All aliases in one automaton. Build once; rebuild when the alias table changes."""

    def __init__(self, aliases: list[AliasRow], version: object) -> None:
        self.version = version
        self.by_norm: dict[str, list[Entry]] = {}
        for row in aliases:
            entry = _entry(row)
            if entry is not None:
                self.by_norm.setdefault(row.alias_norm, []).append(entry)
        # Plurals the sources lack: "convolutional neural networks", "LLMs" (only where no alias has that form).
        plurals: dict[str, list[Entry]] = {}
        for norm, entries in self.by_norm.items():
            for e in entries:
                if e.weak or norm.endswith("s"):
                    continue
                p_norm, p_alias = (norm[:-1] + "ies", e.alias[:-1] + "ies") if (
                    norm.endswith("y") and not e.exact_case) else (norm + "s", e.alias + "s")
                if p_norm not in self.by_norm:
                    plurals.setdefault(p_norm, []).append(Entry(e.concept_id, p_alias, e.origin, e.exact_case, False))
        self.by_norm.update(plurals)
        self._automaton = ahocorasick.Automaton()
        for norm, entries in self.by_norm.items():
            self._automaton.add_word(f" {norm} ", (norm, entries))
        if self.by_norm:
            self._automaton.make_automaton()

    def __len__(self) -> int:
        return len(self.by_norm)

    def __contains__(self, norm: str) -> bool:
        return norm in self.by_norm

    def scan(self, text: str) -> list[Hit]:
        """Every alias in the text (whole words), longest first where two overlap."""
        if not self.by_norm or not text:
            return []
        norm, offsets = _normalize_with_offsets(text)
        padded = f" {norm} "
        found: list[Hit] = []
        for end_idx, (alias_norm, entries) in self._automaton.iter(padded):
            # padded index i ↔ norm index i-1; the key has a space on each side
            start_n = end_idx - len(alias_norm) - 1  # index in norm of the first character
            end_n = start_n + len(alias_norm)  # exclusive
            start, end = offsets[start_n], offsets[end_n - 1] + 1
            surface = text[start:end]
            kept = [e for e in entries if not e.exact_case or case_form(surface) == case_form(e.alias)]
            if kept:
                found.append(Hit(start, end, surface, kept))
        found.sort(key=lambda h: (h.start, -(h.end - h.start)))
        chosen: list[Hit] = []
        last_end = -1
        for hit in found:
            if hit.start >= last_end:
                chosen.append(hit)
                last_end = hit.end
        return chosen


def _normalize_with_offsets(text: str) -> tuple[str, list[int]]:
    """`normalize(text)` plus, for each character of it, its index in the original text."""
    out: list[str] = []
    offsets: list[int] = []
    pending_space = False
    for i, ch in enumerate(text):
        base = strip_accents(ch).lower()
        if base and _WORD_CHAR.match(base[0]) and ch != "_":
            if pending_space and out:
                out.append(" ")
                offsets.append(i)
            pending_space = False
            for b in base:
                out.append(b)
                offsets.append(i)
        else:
            pending_space = True
    return "".join(out), offsets


# -- the bundled seed ---------------------------------------------------------------


def load_seed() -> tuple[str, list[NewConcept]]:
    """The starter dictionary shipped with VectorScout (built by scripts/build_concepts.py)."""
    data_file = resources.files("vectorscout.knowledge.data").joinpath(SEED_RESOURCE)
    with data_file.open("rb") as raw, gzip.open(raw, "rt", encoding="utf-8") as fh:
        payload = json.load(fh)
    concepts = []
    for c in payload["concepts"]:
        title = c.get("wikipedia_title")
        aliases = [(alias, normalize(alias), origin) for alias, origin in c["aliases"]]
        concepts.append(NewConcept(
            id=c["id"], label=c["label"], description=c.get("description") or None, status="canonical",
            origin="seed", wikidata_url=WIKIDATA_URL + c["id"],
            wikipedia_url=WIKIPEDIA_URL + title.replace(" ", "_") if title else None, aliases=aliases,
        ))
    return payload["version"], concepts

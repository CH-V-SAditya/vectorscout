"""Concept linking: which concepts a passage mentions (PLAN.md Phase 3). No network; AI only for close calls.

For each chunk:

1. Dictionary pass: every alias in the text (dictionary.py), whole words,
   exact case for acronyms, generic words skipped.
2. Domain filter: a single ordinary word ("attention", "dropout") counts
   only when the passage is clearly about AI, meaning it (or its document's
   title) also contains at least two different unambiguous AI concepts.
3. One candidate: linked ('dictionary'). Several candidates for one name
   ("CNN": convolutional or cellular): the passage is compared with each
   candidate's description (embedding cosine, or word overlap without
   vectors). A clear winner is linked ('context'); a close call is returned
   for one batched AI decision, made by the workflow (never here).
4. New terms: "Long Form (LF)" definitions whose long form is not in the
   dictionary become provisional concepts (`acronym_definitions`).
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from vectorscout.knowledge.dictionary import Dictionary, Hit, normalize
from vectorscout.storage.repos.concepts import ChunkText, ConceptRow, NewMention

AI_CONTEXT_MIN_CONCEPTS = 2
CONTEXT_MARGIN = 0.06  # winner must beat the runner-up by this much (cosine)
CONTEXT_MIN = 0.30  # and reach at least this similarity
CONFIDENCE = {"strong": 0.95, "weak": 0.8, "context": 0.7, "ai": 0.85}

Similarity = Callable[[ChunkText, Sequence[ConceptRow]], dict[str, float] | None]


@dataclass
class CloseCall:
    """A name with several possible concepts that context could not settle."""

    key: str  # cache key: name + candidates + passage
    chunk: ChunkText
    surface: str
    char_start: int
    candidates: list[ConceptRow]
    scores: dict[str, float] = field(default_factory=dict)


@dataclass
class LinkResult:
    mentions: list[NewMention] = field(default_factory=list)
    close_calls: list[CloseCall] = field(default_factory=list)
    chunk_ids: list[int] = field(default_factory=list)


def close_call_key(surface: str, candidate_ids: Sequence[str], passage: str) -> str:
    raw = "\x1f".join([normalize(surface), *sorted(candidate_ids), normalize(passage)[:600]])
    return hashlib.sha256(raw.encode()).hexdigest()


def _strong_concepts(hits: list[Hit]) -> set[str]:
    return {h.concept_ids[0] for h in hits if not h.weak and len(h.concept_ids) == 1}


def link_chunks(chunks: Sequence[ChunkText], dictionary: Dictionary, concepts: Callable[[list[str]], dict],
                similarity: Similarity) -> LinkResult:
    """Mentions for these chunks, plus the close calls left for the AI."""
    result = LinkResult(chunk_ids=[c.id for c in chunks])
    title_strong: dict[int, set[str]] = {}
    for chunk in chunks:
        if chunk.document_id not in title_strong:
            title_strong[chunk.document_id] = _strong_concepts(dictionary.scan(chunk.title))
        hits = dictionary.scan(chunk.text)
        ai_context = len(_strong_concepts(hits) | title_strong[chunk.document_id]) >= AI_CONTEXT_MIN_CONCEPTS
        ambiguous: list[Hit] = []
        for hit in hits:
            if hit.weak and not ai_context:
                continue
            ids = hit.concept_ids
            if len(ids) == 1:
                level = "weak" if hit.weak else "strong"
                result.mentions.append(NewMention(chunk.id, ids[0], hit.surface, hit.start, "dictionary",
                                                  CONFIDENCE[level]))
            else:
                ambiguous.append(hit)
        if not ambiguous:
            continue
        rows = concepts(sorted({i for h in ambiguous for i in h.concept_ids}))
        for hit in ambiguous:
            candidates = [rows[i] for i in hit.concept_ids if i in rows]
            scores = similarity(chunk, candidates) or _word_overlap(chunk.text, candidates)
            ranked = sorted(candidates, key=lambda c: scores.get(c.id, 0.0), reverse=True)
            best, second = (scores.get(c.id, 0.0) for c in (ranked + ranked)[:2])
            if len(ranked) == 1 or (best >= CONTEXT_MIN and best - second >= CONTEXT_MARGIN):
                confidence = min(0.9, CONFIDENCE["context"] + (best - second))
                result.mentions.append(NewMention(chunk.id, ranked[0].id, hit.surface, hit.start, "context",
                                                  confidence))
            else:
                key = close_call_key(hit.surface, [c.id for c in candidates], chunk.text)
                result.close_calls.append(CloseCall(key, chunk, hit.surface, hit.start, ranked, scores))
    return result


_STOP = frozenset([
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "in", "is", "it", "its", "of", "on",
    "or", "that", "the", "this", "to", "was", "we", "with"
])


def _words(text: str) -> set[str]:
    return {w for w in normalize(text).split() if w not in _STOP and len(w) > 2}


def _word_overlap(text: str, candidates: Sequence[ConceptRow]) -> dict[str, float]:
    """Fallback context score without vectors: share of a candidate's description words found in the passage."""
    words = _words(text)
    out = {}
    for c in candidates:
        described = _words(f"{c.label} {c.description or ''}")
        out[c.id] = len(words & described) / math.sqrt(len(described) or 1)
    return out


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


# -- new terms ----------------------------------------------------------------------

_SMALL = frozenset(["a", "an", "and", "for", "in", "of", "on", "the", "to", "with", "via", "by"])
_DEFINITION = re.compile(r"((?:[A-Za-z][\w'’-]*\s+){1,9}[A-Za-z][\w'’-]*)\s*\(\s*([A-Z][A-Za-z0-9-]{1,11})\s*\)")


@dataclass(frozen=True)
class Definition:
    long_form: str
    acronym: str
    chunk_id: int


def _initials(words: list[str]) -> str:
    out = []
    for w in words:
        if w.lower() in _SMALL:
            continue
        parts = [p for p in re.split(r"[-’']", w) if p]
        out.extend(p[0] for p in parts)
    return "".join(out).upper()


def acronym_definitions(chunks: Sequence[ChunkText]) -> list[Definition]:
    """"Mixture of Depths (MoD)" style definitions: the shortest run of words before the brackets whose
    initials spell the acronym (small words such as "of" may be skipped)."""
    found: dict[str, Definition] = {}
    for chunk in chunks:
        for m in _DEFINITION.finditer(chunk.text):
            acronym = m.group(2)
            core = acronym.removesuffix("s")
            # Mixed case ("LoRA", "MoE"): the capitals are the initials; all capitals ("DPO"): every letter.
            letters = "".join(ch for ch in core if ch.isupper()) if any(ch.islower() for ch in core) else \
                re.sub(r"[^A-Za-z]", "", core).upper()
            if len(letters) < 2:
                continue
            words = m.group(1).split()
            for n in range(1, len(words) + 1):
                tail = words[-n:]
                if tail[0].lower() in _SMALL:
                    continue
                initials = _initials(tail)
                if initials == letters:
                    long_form = " ".join(tail).strip(" ,;:")
                    if len(tail) >= 2:
                        found.setdefault(normalize(long_form), Definition(long_form, acronym.removesuffix("s"),
                                                                          chunk.id))
                    break
                if len(initials) > len(letters):
                    break
    return list(found.values())


def singular(norm: str) -> str:
    """Last word made singular, for plural forms the dictionary lacks ("large language models")."""
    if norm.endswith("ies") and len(norm) > 4:
        return norm[:-3] + "y"
    if norm.endswith("s") and not norm.endswith("ss") and len(norm) > 3:
        return norm[:-1]
    return norm

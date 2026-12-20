"""Hybrid retrieval: keyword (BM25) and vector search, merged by reciprocal rank fusion.

docs/DATABASE.md §6.3: the top 30 of each, both limited to the active path's
documents, fused; then the best chunk of each document first, so one long
document cannot fill every slot in the prompt.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from vectorscout.storage.repos.documents import ChunkHit, DocumentRow

RRF_K = 60
CANDIDATES = 30

_TOKEN = re.compile(r"[^\W_]+(?:[-'][^\W_]+)*", re.UNICODE)
_STOP = frozenset((
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "how", "in", "into", "is", "it", "its",
    "of", "on", "or", "that", "the", "this", "to", "vs", "what", "when", "where", "which", "who", "why",
    "with", "about",
))


@dataclass(frozen=True)
class Evidence:
    """One retrieved chunk with its document; prompts number these S1, S2…"""

    document: DocumentRow
    chunk_id: int
    text: str
    score: float
    keyword_hit: bool


def fts_query(text: str) -> str | None:
    """A safe FTS5 query: each term quoted, any term may match (BM25 ranks the best first)."""
    terms = [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]
    if not terms:
        terms = _TOKEN.findall(text.lower())
    terms = list(dict.fromkeys(terms))[:12]
    if not terms:
        return None
    return " OR ".join('"' + t.replace('"', "") + '"' for t in terms)


def phrase_query(names: list[str]) -> str | None:
    """An FTS5 query matching any of these names as a phrase ("retrieval augmented generation" OR "rag")."""
    phrases = []
    for name in names:
        tokens = _TOKEN.findall(name.lower())
        if tokens:
            phrases.append('"' + " ".join(tokens) + '"')
    phrases = list(dict.fromkeys(phrases))[:25]
    return " OR ".join(phrases) or None


def fuse(keyword: list[ChunkHit], vector: list[ChunkHit]) -> list[tuple[ChunkHit, float, bool]]:
    """Reciprocal rank fusion. Returns (hit, fused score, had a keyword match), best first."""
    scores: dict[int, float] = {}
    hits: dict[int, ChunkHit] = {}
    keyword_ids = {h.chunk_id for h in keyword}
    for ranked in (keyword, vector):
        for rank, hit in enumerate(ranked, start=1):
            scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + 1.0 / (RRF_K + rank)
            hits.setdefault(hit.chunk_id, hit)
    order = sorted(scores, key=lambda cid: (-scores[cid], cid))
    return [(hits[cid], scores[cid], cid in keyword_ids) for cid in order]


def diversify(fused: list[tuple[ChunkHit, float, bool]], k: int) -> list[tuple[ChunkHit, float, bool]]:
    """Best chunk of each document first, then second-best chunks, up to k."""
    firsts, rest, seen = [], [], set()
    for entry in fused:
        (firsts if entry[0].document_id not in seen else rest).append(entry)
        seen.add(entry[0].document_id)
    return (firsts + rest)[:k]

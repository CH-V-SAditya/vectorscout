"""Split document text into chunks for search (docs/DATABASE.md §6.3).

Abstracts are one chunk. Longer texts (blog bodies, full papers) become
~350-token chunks with a 50-token overlap. Tokens are estimated from words
(about 1.3 tokens per English word), which is close enough for sizing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

TOKENS_PER_WORD = 1.3
CHUNK_TOKENS = 350
OVERLAP_TOKENS = 50

_WORD = re.compile(r"\S+")


@dataclass(frozen=True)
class Chunk:
    seq: int
    text: str
    char_start: int
    char_end: int
    token_count: int


def estimate_tokens(text: str) -> int:
    return max(1, round(len(_WORD.findall(text)) * TOKENS_PER_WORD))


def chunk_text(text: str, title: str | None = None, *, chunk_tokens: int = CHUNK_TOKENS,
               overlap_tokens: int = OVERLAP_TOKENS) -> list[Chunk]:
    """Chunks of `text`; offsets point into `text`. The title leads the first chunk so it is searchable."""
    words = list(_WORD.finditer(text))
    prefix = f"{title.strip()}\n" if title and title.strip() else ""
    if not words:
        return [Chunk(0, prefix.strip(), 0, 0, estimate_tokens(prefix))] if prefix else []
    per_chunk = max(1, int(chunk_tokens / TOKENS_PER_WORD))
    overlap = min(per_chunk - 1, int(overlap_tokens / TOKENS_PER_WORD))
    if len(words) <= per_chunk + overlap:  # an abstract or a short post: one chunk
        body = text[words[0].start():words[-1].end()]
        return [Chunk(0, prefix + body, words[0].start(), words[-1].end(), estimate_tokens(prefix + body))]
    chunks: list[Chunk] = []
    start = 0
    while start < len(words):
        end = min(start + per_chunk, len(words))
        a, b = words[start].start(), words[end - 1].end()
        body = (prefix if not chunks else "") + text[a:b]
        chunks.append(Chunk(len(chunks), body, a, b, estimate_tokens(body)))
        if end == len(words):
            break
        start = end - overlap
    return chunks

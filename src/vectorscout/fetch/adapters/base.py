"""The common shape every adapter produces (PLAN.md §4.1, stage 5)."""

from __future__ import annotations

from dataclasses import dataclass, field

MAX_CHUNKED_WORDS = 3000  # ~11 chunks; the full body is still stored


class AdapterError(ValueError):
    """A response could not be parsed."""


@dataclass
class SourceDocument:
    kind: str  # paper, blog_post
    title: str
    url: str  # canonical URL; arXiv papers link to their abstract page
    publisher: str
    authors: list[str] = field(default_factory=list)
    published_at: str | None = None  # ISO-8601 UTC
    abstract: str | None = None
    body_text: str | None = None
    tags: list[str] = field(default_factory=list)
    image_url: str | None = None
    identifiers: list[tuple[str, str]] = field(default_factory=list)  # (scheme, value), e.g. ("arxiv", "2005.11401")
    upvotes: int | None = None  # community votes (Hugging Face Daily Papers), used for ranking

    def identifier(self, scheme: str) -> str | None:
        return next((v for s, v in self.identifiers if s == scheme), None)

    @property
    def text(self) -> str:
        """The text that is chunked and searched: the body if there is one, else the abstract."""
        return (self.body_text or self.abstract or "").strip()

    @property
    def lead(self) -> str:
        """What is chunked: the text, capped so a very long post stays cheap to index and embed."""
        words = self.text.split()
        return " ".join(words[:MAX_CHUNKED_WORDS]) if len(words) > MAX_CHUNKED_WORDS else self.text

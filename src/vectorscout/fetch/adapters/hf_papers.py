"""Hugging Face Daily Papers (`/api/daily_papers`): papers the community picked today.

Every entry is an arXiv paper, so documents link to the arXiv abstract page
and deduplicate with arXiv results by ID. Polled every 6 hours, one request.
"""

from __future__ import annotations

import json

from vectorscout.fetch.adapters.base import AdapterError, SourceDocument
from vectorscout.fetch.normalize import arxiv_abs_url, arxiv_id, clean_text, iso_utc

URL = "https://huggingface.co/api/daily_papers"


def parse(text: str) -> list[SourceDocument]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AdapterError(f"Hugging Face returned invalid JSON: {exc.msg}") from exc
    if not isinstance(data, list):
        raise AdapterError("Hugging Face Daily Papers: expected a list")
    docs: list[SourceDocument] = []
    for entry in data:
        paper = entry.get("paper") or {}
        ident = arxiv_id(str(paper.get("id") or ""))
        title = clean_text(paper.get("title") or entry.get("title"))
        if not ident or not title:
            continue
        authors = [clean_text(a.get("name")) for a in paper.get("authors") or [] if a.get("name")]
        docs.append(SourceDocument(
            kind="paper",
            title=title,
            url=arxiv_abs_url(ident),
            publisher="arXiv",
            authors=authors,
            published_at=iso_utc(paper.get("publishedAt") or entry.get("publishedAt")),
            abstract=clean_text(paper.get("summary") or entry.get("summary")) or None,
            image_url=entry.get("thumbnail") or None,
            tags=["hf-daily"],
            identifiers=[("arxiv", ident), ("hf", ident)],
            upvotes=_int(paper.get("upvotes")),
        ))
    return docs


def _int(value) -> int | None:
    return value if isinstance(value, int) and value >= 0 else None

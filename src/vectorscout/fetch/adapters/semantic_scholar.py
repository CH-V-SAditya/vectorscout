"""Semantic Scholar Graph API: paper search.

Without an API key requests share a public pool (about 100 per 5 minutes),
so VectorScout sends at most one every 3 seconds; with a free key, one per
second. Only the fields used are requested.
"""

from __future__ import annotations

import json

from vectorscout.fetch.adapters.base import AdapterError, SourceDocument
from vectorscout.fetch.normalize import arxiv_abs_url, clean_text, doi_url, iso_utc

SEARCH_URL = "https://api.semanticscholar.org/graph/v1/paper/search"
HOST = "api.semanticscholar.org"
FIELDS = "title,abstract,year,publicationDate,authors,externalIds,url,venue"
PUBLISHER = "Semantic Scholar"


def search_params(topic: str, limit: int = 20) -> dict[str, str]:
    return {"query": clean_text(topic), "limit": str(limit), "fields": FIELDS}


def classic_params(topic: str, until_year: int, min_citations: int, limit: int = 20) -> dict[str, str]:
    """Older, widely cited papers on a topic (`archive`): published up to `until_year`, cited at least
    `min_citations` times (the API's `year` and `minCitationCount` filters)."""
    return {**search_params(topic, limit), "year": f"-{until_year}", "minCitationCount": str(min_citations)}


def headers(api_key: str | None) -> dict[str, str]:
    return {"x-api-key": api_key} if api_key else {}


def parse_search(text: str) -> list[SourceDocument]:
    """Papers with an abstract and an arXiv ID or DOI (the citation contract); others are skipped."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AdapterError(f"Semantic Scholar returned invalid JSON: {exc.msg}") from exc
    docs: list[SourceDocument] = []
    for paper in data.get("data") or []:
        title = clean_text(paper.get("title"))
        abstract = clean_text(paper.get("abstract"))
        ext = paper.get("externalIds") or {}
        arxiv = ext.get("ArXiv")
        doi = ext.get("DOI")
        if not title or not abstract or not (arxiv or doi):
            continue
        identifiers: list[tuple[str, str]] = []
        if arxiv:
            identifiers.append(("arxiv", str(arxiv)))
        if doi:
            identifiers.append(("doi", str(doi).lower()))
        if paper.get("paperId"):
            identifiers.append(("s2", str(paper["paperId"])))
        published = paper.get("publicationDate") or (f"{paper['year']}-01-01" if paper.get("year") else None)
        docs.append(SourceDocument(
            kind="paper",
            title=title,
            url=arxiv_abs_url(str(arxiv)) if arxiv else doi_url(str(doi)),
            publisher="arXiv" if arxiv else (clean_text(paper.get("venue")) or PUBLISHER),
            authors=[clean_text(a.get("name")) for a in paper.get("authors") or [] if a.get("name")],
            published_at=iso_utc(published),
            abstract=abstract,
            identifiers=identifiers,
        ))
    return docs

"""arXiv: the search API (Atom) and the daily RSS feeds.

Terms (PLAN.md §4.3): one request every 3 seconds, one connection, all hosts
counted together; use export.arxiv.org; link users to abstract pages; never
redistribute e-prints. Metadata (titles, abstracts) is CC0.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Sequence

from vectorscout.fetch.adapters.base import AdapterError, SourceDocument
from vectorscout.fetch.normalize import arxiv_abs_url, arxiv_id, clean_text, iso_utc

API_URL = "https://export.arxiv.org/api/query"
PUBLISHER = "arXiv"

_ATOM = "{http://www.w3.org/2005/Atom}"
_ARXIV = "{http://arxiv.org/schemas/atom}"
_DC = "{http://purl.org/dc/elements/1.1/}"
_SAFE = re.compile(r'[^\w\s\-.]')


def search_params(topic: str, max_results: int = 25, terms: Sequence[str] | None = None) -> dict[str, str]:
    """One phrase query across all fields, most relevant first, many results per request.

    With `terms`, every term must appear (each as a phrase, joined by AND) instead of the whole topic as one
    phrase: a long phrase rarely occurs word for word in an abstract.
    """
    parts = [p for p in (clean_text(_SAFE.sub(" ", t)) for t in (terms or [topic])) if p]
    return {
        "search_query": " AND ".join(f'all:"{p}"' for p in parts),
        "start": "0",
        "max_results": str(max_results),
        "sortBy": "relevance",
        "sortOrder": "descending",
    }


def _parse_xml(text: str) -> ET.Element:
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:
        raise AdapterError(f"arXiv returned invalid XML: {exc}") from exc


def parse_api(text: str) -> list[SourceDocument]:
    root = _parse_xml(text)
    docs: list[SourceDocument] = []
    for entry in root.findall(f"{_ATOM}entry"):
        ident = arxiv_id(entry.findtext(f"{_ATOM}id"))
        title = clean_text(entry.findtext(f"{_ATOM}title"))
        if not ident or not title or title.lower() == "error":
            continue
        identifiers = [("arxiv", ident)]
        doi = clean_text(entry.findtext(f"{_ARXIV}doi"))
        if doi:
            identifiers.append(("doi", doi.lower()))
        primary = entry.find(f"{_ARXIV}primary_category")
        tags = [c.get("term", "") for c in entry.findall(f"{_ATOM}category") if c.get("term")]
        if primary is not None and primary.get("term") in tags:
            tags.remove(primary.get("term"))
            tags.insert(0, primary.get("term"))
        docs.append(SourceDocument(
            kind="paper",
            title=title,
            url=arxiv_abs_url(ident),
            publisher=PUBLISHER,
            authors=[clean_text(a.findtext(f"{_ATOM}name")) for a in entry.findall(f"{_ATOM}author")],
            published_at=iso_utc(entry.findtext(f"{_ATOM}published")),
            abstract=clean_text(entry.findtext(f"{_ATOM}summary")) or None,
            tags=tags,
            identifiers=identifiers,
        ))
    return docs


_ABSTRACT_RE = re.compile(r"^arXiv:\S+\s+Announce Type:\s*\S+\s*Abstract:\s*", re.IGNORECASE)


def parse_rss(text: str) -> list[SourceDocument]:
    """rss.arxiv.org/rss/<category>: new and cross-listed papers of the day (empty at weekends)."""
    root = _parse_xml(text)
    docs: list[SourceDocument] = []
    for item in root.iter("item"):
        ident = arxiv_id(item.findtext("link")) or arxiv_id(item.findtext("guid"))
        title = clean_text(item.findtext("title"))
        if not ident or not title:
            continue
        announce = clean_text(item.findtext(f"{_ARXIV}announce_type"))
        if announce.startswith("replace"):
            continue  # updated versions of older papers are not news
        abstract = _ABSTRACT_RE.sub("", clean_text(item.findtext("description")))
        creators = clean_text(item.findtext(f"{_DC}creator"))
        docs.append(SourceDocument(
            kind="paper",
            title=title,
            url=arxiv_abs_url(ident),
            publisher=PUBLISHER,
            authors=[a.strip() for a in creators.split(",") if a.strip()],
            published_at=iso_utc(item.findtext("pubDate")),
            abstract=abstract or None,
            tags=[c.text for c in item.findall("category") if c.text],
            identifiers=[("arxiv", ident)],
        ))
    return docs

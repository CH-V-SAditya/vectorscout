"""RSS and Atom feeds (blogs, news sites, Substack), parsed with feedparser.

feedparser reads RSS 0.9x/1.0/2.0 and Atom, and recovers what it can from
malformed feeds (a "bozo" feed with readable entries is still used). Each
entry becomes a `blog_post` SourceDocument identified by its GUID.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urljoin

import feedparser

from vectorscout.fetch.adapters.base import AdapterError, SourceDocument
from vectorscout.fetch.normalize import canonical_url, clean_text, html_to_text, iso_utc

MAX_ITEMS = 50  # a feed never yields more than this per poll
_IMAGE_TYPES = ("image/jpeg", "image/png", "image/webp", "image/gif")


@dataclass
class Feed:
    title: str
    link: str | None
    kind: str  # rss or atom
    documents: list[SourceDocument] = field(default_factory=list)


def looks_like_feed(text: str) -> bool:
    head = text.lstrip()[:600].lower()
    return any(tag in head for tag in ("<rss", "<feed", "<rdf:rdf")) or (
        head.startswith("<?xml") and any(tag in text[:3000].lower() for tag in ("<rss", "<feed", "<rdf:rdf")))


def parse(text: str, *, publisher: str | None = None, base_url: str | None = None) -> Feed:
    if not text.strip():
        raise AdapterError("the feed was empty")
    parsed = feedparser.parse(text, sanitize_html=False, resolve_relative_uris=False)
    version = parsed.get("version") or ""
    if not version and not parsed.entries:
        problem = parsed.get("bozo_exception")
        raise AdapterError(f"not an RSS or Atom feed ({problem})" if problem else "not an RSS or Atom feed")
    meta = parsed.feed
    title = clean_text(meta.get("title")) or publisher or "Untitled feed"
    link = meta.get("link") or base_url
    feed = Feed(title=title, link=link, kind="atom" if version.startswith("atom") else "rss")
    for entry in parsed.entries[:MAX_ITEMS]:
        doc = _document(entry, publisher or title, base_url or link)
        if doc is not None:
            feed.documents.append(doc)
    return feed


def _document(entry, publisher: str, base_url: str | None) -> SourceDocument | None:
    title = clean_text(html_to_text(entry.get("title")))
    link = entry.get("link") or ""
    if base_url and link:
        link = urljoin(base_url, link)
    if not title or not link.startswith(("http://", "https://")):
        return None  # citation contract: every item needs a title and a link
    summary = html_to_text(entry.get("summary"))
    body = ""
    for content in entry.get("content") or []:
        text = html_to_text(content.get("value"))
        if len(text) > len(body):
            body = text
    published = iso_utc(entry.get("published") or entry.get("updated"))
    guid = clean_text(entry.get("id")) or canonical_url(link)
    authors = [clean_text(a.get("name")) for a in entry.get("authors") or [] if clean_text(a.get("name"))]
    if not authors and entry.get("author"):
        authors = [clean_text(entry.get("author"))]
    tags = [clean_text(t.get("term")) for t in entry.get("tags") or [] if clean_text(t.get("term"))]
    return SourceDocument(
        kind="blog_post",
        title=title,
        url=link,
        publisher=publisher,
        authors=authors,
        published_at=published,
        abstract=_lead(summary or body) or None,
        body_text=body if len(body) > len(summary) else None,
        tags=tags[:10],
        image_url=_image(entry),
        identifiers=[("guid", guid[:500])],
    )


def _lead(text: str, limit: int = 600) -> str:
    """A short description: feeds often put the whole post in the summary."""
    text = clean_text(text)
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(". ", 1)[0]
    return cut + "." if len(cut) > limit // 2 else text[:limit].rsplit(" ", 1)[0] + "…"


def _image(entry) -> str | None:
    for media in entry.get("media_content") or []:
        url = media.get("url")
        if url and (media.get("medium") == "image" or (media.get("type") or "").startswith("image/")):
            return url
    for thumb in entry.get("media_thumbnail") or []:
        if thumb.get("url"):
            return thumb["url"]
    for link in entry.get("links") or []:
        if link.get("rel") == "enclosure" and link.get("type") in _IMAGE_TYPES:
            return link.get("href")
    return None

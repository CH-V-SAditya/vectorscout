"""The WordPress REST API (`/wp-json/wp/v2/posts`): used when a site has no feed.

Only the needed fields are requested (`_fields`), as PLAN.md §4.3 asks.
"""

from __future__ import annotations

import json
from urllib.parse import urlsplit

from vectorscout.fetch.adapters.base import AdapterError, SourceDocument
from vectorscout.fetch.normalize import clean_text, html_to_text, iso_utc

POSTS_PATH = "/wp-json/wp/v2/posts"
FIELDS = "id,date_gmt,link,title,excerpt,content"


def posts_url(site_url: str) -> str:
    parts = urlsplit(site_url)
    return f"{parts.scheme or 'https'}://{parts.netloc}{POSTS_PATH}"


def posts_params(per_page: int = 20) -> dict[str, str]:
    return {"per_page": str(per_page), "_fields": FIELDS, "orderby": "date"}


def parse_posts(text: str, publisher: str) -> list[SourceDocument]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AdapterError(f"WordPress returned invalid JSON: {exc.msg}") from exc
    if not isinstance(data, list):
        raise AdapterError("WordPress: expected a list of posts")
    docs = []
    for post in data:
        if not isinstance(post, dict):
            continue
        title = clean_text(html_to_text((post.get("title") or {}).get("rendered")))
        link = post.get("link") or ""
        if not title or not link.startswith(("http://", "https://")):
            continue
        excerpt = html_to_text((post.get("excerpt") or {}).get("rendered"))
        body = html_to_text((post.get("content") or {}).get("rendered"))
        date = post.get("date_gmt")
        docs.append(SourceDocument(
            kind="blog_post",
            title=title,
            url=link,
            publisher=publisher,
            published_at=iso_utc(f"{date}Z" if date and not date.endswith("Z") else date),
            abstract=excerpt or None,
            body_text=body or None,
            identifiers=[("wp", f"{urlsplit(link).netloc}:{post.get('id')}")],
        ))
    return docs

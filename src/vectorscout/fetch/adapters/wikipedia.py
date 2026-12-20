"""Wikipedia (MediaWiki API) adapter: other names of an article (docs/API_FLOW.md §5).

Redirects to an article are its other names and common misspellings
("Retrieval augmented generation", "RAG (AI)"). Redirects to a section of an
article name a narrower idea and are left out.
"""

from __future__ import annotations

import json

from vectorscout.fetch.adapters.base import AdapterError

API_URL = "https://en.wikipedia.org/w/api.php"
HOST = "en.wikipedia.org"


def redirect_params(title: str) -> dict[str, str | int]:
    return {"action": "query", "titles": title, "prop": "redirects", "rdprop": "title|fragment",
            "rdnamespace": 0, "rdlimit": 100, "redirects": 1, "format": "json"}


def parse_redirects(text: str) -> list[str]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AdapterError(f"Wikipedia returned invalid JSON: {exc.msg}") from exc
    names = []
    for page in data.get("query", {}).get("pages", {}).values():
        names += [rd["title"] for rd in page.get("redirects", []) if "fragment" not in rd]
    return names

"""Tavily Search API: web search for concept research (PLAN.md Phase 5b).

Used instead of Google grounding, whose terms forbid storing or learning from
results (VectorScout_Development_Challenges.md §2.2). One basic search costs one
credit (1,000 free a month); the free plan allows 100 requests a minute. The
key goes in the Authorization header only, never in a URL or a log line.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from vectorscout.fetch.adapters.base import AdapterError
from vectorscout.fetch.normalize import clean_text

SEARCH_URL = "https://api.tavily.com/search"
HOST = "api.tavily.com"
SEARCH_MODEL = "tavily-basic"  # how a search is named in the usage log (one credit)
FREE_CREDITS = 1000  # a month, on the free plan
MAX_QUERY_CHARS = 400
# Wikipedia's lead is fetched separately; repeating it would waste result slots.
EXCLUDE_DOMAINS = ["wikipedia.org"]

PROBLEMS = {
    400: "the search request was not accepted",
    401: "the Tavily key was not accepted (check TAVILY_API_KEY)",
    422: "the search request was not accepted",
    432: "the Tavily plan's monthly searches are used up",
    433: "the Tavily pay-as-you-go limit is reached",
    434: "Tavily is busy right now",
}


@dataclass(frozen=True)
class WebResult:
    title: str
    url: str
    content: str
    score: float
    published_at: str | None = None


def search_body(query: str, max_results: int = 5, *, exclude_wikipedia: bool = True) -> dict:
    """A basic search (one credit): snippets only, no generated answer, no raw pages."""
    body = {
        "query": clean_text(query)[:MAX_QUERY_CHARS],
        "search_depth": "basic",
        "max_results": max_results,
        "topic": "general",
        "include_answer": False,
        "include_raw_content": False,
        "include_images": False,
    }
    if exclude_wikipedia:
        body["exclude_domains"] = EXCLUDE_DOMAINS
    return body


def headers(api_key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_key}"}


def parse_search(text: str) -> list[WebResult]:
    """Results with a title, an http(s) URL and some content, best first."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AdapterError(f"Tavily returned invalid JSON: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise AdapterError("Tavily returned an unexpected reply")
    out: list[WebResult] = []
    for item in data.get("results") or []:
        title, url, content = clean_text(item.get("title")), str(item.get("url") or ""), clean_text(item.get("content"))
        if not title or not content or not url.startswith(("http://", "https://")):
            continue
        try:
            score = float(item.get("score") or 0.0)
        except (TypeError, ValueError):
            score = 0.0
        out.append(WebResult(title, url, content, score, item.get("published_date") or None))
    return sorted(out, key=lambda r: -r.score)


def problem(status: int | None) -> str:
    return PROBLEMS.get(status or 0, f"Tavily answered HTTP {status}" if status else "Tavily could not be reached")

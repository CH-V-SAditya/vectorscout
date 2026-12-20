"""`source add <url>`, `source list`, `source remove <name>` (PLAN.md §4.2).

`source add` finds the site's feed (the URL itself, a <link rel="alternate">
tag, the common feed paths, or the WordPress API), checks robots.txt, shows
the latest three titles and follows the source only once the user confirms.
The items it fetched are stored at once, so nothing is fetched twice.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from vectorscout.fetch.pipeline import NEW_SOURCE_INTERVAL_S, Discovery, DiscoveryError, FetchPipeline
from vectorscout.knowledge.api import KnowledgeAPI


class SourceError(Exception):
    """The message is shown to the user."""


@dataclass
class Added:
    name: str
    url: str
    kind: str
    stored: int
    interval_h: int


@dataclass
class SourceInfo:
    name: str
    kind: str
    url: str
    state: str
    is_default: bool
    last_polled_at: str | None
    next_poll_at: str
    last_status: int | None
    failure_count: int
    documents: int


class SourceWorkflow:
    def __init__(self, knowledge: KnowledgeAPI, fetch: FetchPipeline | None) -> None:
        self.knowledge = knowledge
        self.fetch = fetch

    def _pipeline(self) -> FetchPipeline:
        if self.fetch is None:
            raise SourceError("Fetching is unavailable in this run.")
        return self.fetch

    def add(self, text: str, confirm: Callable[[str], bool]) -> Added | None:
        """None when the user declines."""
        text = text.strip().strip("\"'")
        if not text:
            raise SourceError("Give a site or feed URL, for example: source add https://www.kdnuggets.com")
        fetch = self._pipeline()
        try:
            found = fetch.discover(text)
        except DiscoveryError as exc:
            raise SourceError(str(exc)) from exc
        same = fetch.followed(found.url)
        if same is not None:
            raise SourceError(f"Already following {same['name']} ({found.url}).")
        if not confirm(_question(found)):
            return None
        source_id = fetch.follow(found)
        stored = self.knowledge.store_documents(found.documents, None, "feed", source_id, embed=False)
        name = next(s["name"] for s in fetch.sources() if s["id"] == source_id)
        return Added(name, found.url, found.kind, stored.created, NEW_SOURCE_INTERVAL_S // 3600)

    def remove(self, name: str) -> tuple[str, str]:
        """Returns (name, url) of the source no longer followed."""
        name = name.strip().strip("\"'")
        fetch = self._pipeline()
        row = fetch.source_named(name)
        if row is None:
            names = ", ".join(s["name"] for s in fetch.sources())
            raise SourceError(f"No followed source is called {name}. Followed: {names}")
        fetch.unfollow(row["id"])
        return row["name"], row["url"]

    def list(self) -> list[SourceInfo]:
        return [SourceInfo(r["name"], r["kind"], r["url"], r["state"], bool(r["is_default"]), r["last_polled_at"],
                           r["next_poll_at"], r["last_status"], r["failure_count"], r["documents"])
                for r in self._pipeline().sources()]


def _question(found: Discovery) -> str:
    titles = [d.title for d in found.documents[:3]]
    latest = "".join(f"\n  {i}. {t}" for i, t in enumerate(titles, 1)) or "\n  (no items yet)"
    kind = {"rss": "RSS feed", "atom": "Atom feed", "wordpress": "WordPress API"}[found.kind]
    return f"Follow {found.name or found.host} ({kind}: {found.url})? Latest:{latest}\nFollow it"

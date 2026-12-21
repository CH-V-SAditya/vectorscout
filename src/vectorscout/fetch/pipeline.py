"""FetchPipeline: the single entry point for fetching (docs/API_FLOW.md §3.3).

Every request goes through: limiter slot → conditional GET → adapter →
normalized SourceDocuments. Storing them (deduplication against the database,
chunks, vectors, path links) is the Knowledge API's job.

Phase 2 builds the paper sources (arXiv, Semantic Scholar, Hugging Face Daily
Papers); Phase 3 adds concept lookups (Wikidata, Wikipedia); Phase 4 adds blog
feeds (RSS, Atom, WordPress), `robots.txt` and `source add` discovery.

Polling fetches different hosts in parallel (at most 4 at once) and each host's
sources one after another; worker threads only fetch and parse, and every
database write happens on the caller's thread.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urlsplit

from vectorscout.fetch import discovery, robots, scheduler
from vectorscout.fetch.adapters import arxiv, feeds, hf_papers, semantic_scholar, tavily, wikidata, wikipedia, wordpress
from vectorscout.fetch.adapters.base import AdapterError, SourceDocument
from vectorscout.fetch.http import FetchError, HttpClient, TooLarge
from vectorscout.fetch.limiter import RateLimited
from vectorscout.fetch.normalize import limit_key
from vectorscout.storage.db import Database
from vectorscout.storage.repos import fetch_state

PROVIDERS = ("arxiv", "semantic_scholar")
PROVIDER_NAMES = {"arxiv": "arXiv", "semantic_scholar": "Semantic Scholar", "wikidata": "Wikidata",
                  "wikipedia": "Wikipedia", "tavily": "Tavily"}
SITE_KINDS = {"rss", "atom", "wordpress"}  # websites: robots.txt applies
BUILT_KINDS = {"arxiv_rss", "hf_daily_papers", *SITE_KINDS}
NEW_SOURCE_INTERVAL_S = 6 * 3600

ARXIV_INTERVAL_MS = 3000
S2_INTERVAL_MS = 3000
S2_INTERVAL_WITH_KEY_MS = 1000
# Wikimedia (2026): 10 requests/min without contact details in the user agent, 200/min with them.
WIKIMEDIA_INTERVAL_MS = 6000
TAVILY_INTERVAL_MS = 1000  # the free plan allows 100 a minute; one a second is plenty
WEB_RESULTS = 5
IMAGE_MAX_BYTES = 5_000_000  # a source's picture for `doc`; larger files are skipped
IMAGE_ACCEPT = "image/png,image/jpeg,image/webp,image/gif;q=0.8"
MAX_LINK_PAGES = 3  # an article with more than 1500 links is cut there (P5)
WIKIMEDIA_INTERVAL_WITH_CONTACT_MS = 1000


def limit_intervals(s2_api_key: str | None, contact: str | None = None) -> dict[str, int]:
    """Published limits, applied to `host_limits` on first use (they can change; see PLAN.md §4.3)."""
    wikimedia = WIKIMEDIA_INTERVAL_WITH_CONTACT_MS if contact else WIKIMEDIA_INTERVAL_MS
    return {
        "arxiv.org": ARXIV_INTERVAL_MS,
        semantic_scholar.HOST: S2_INTERVAL_WITH_KEY_MS if s2_api_key else S2_INTERVAL_MS,
        wikidata.HOST: wikimedia,
        wikipedia.HOST: wikimedia,
        tavily.HOST: TAVILY_INTERVAL_MS,
    }


@dataclass
class ProviderResult:
    provider: str
    documents: list[SourceDocument] = field(default_factory=list)
    problem: str | None = None


@dataclass
class PollReport:
    documents: list[tuple[int, SourceDocument]] = field(default_factory=list)  # (source_id, document)
    polled: list[str] = field(default_factory=list)
    not_modified: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # kinds not built yet
    blocked: list[str] = field(default_factory=list)  # robots.txt says no
    problems: list[str] = field(default_factory=list)
    due: int = 0
    unanswered: int = 0  # sources whose host gave no answer at all (offline?), not an HTTP error status


@dataclass
class _Polled:
    """What a worker found for one source (no database access in workers)."""

    source: fetch_state.SourceRow
    result: object = None  # FetchResult
    documents: list[SourceDocument] = field(default_factory=list)
    error: Exception | None = None
    parse_error: AdapterError | None = None
    blocked: bool = False
    robots: tuple[str, int | None, str] | None = None  # (host, status, body) when fetched now


class DiscoveryError(Exception):
    """`source add` found no usable feed; the message says why."""


class ImageUnavailable(Exception):
    """A source's image could not be used (robots.txt, network, not an image, too large). The reason is shown."""


@dataclass
class Discovery:
    name: str
    kind: str  # rss, atom or wordpress
    url: str
    site_url: str
    host: str
    documents: list[SourceDocument]
    etag: str | None = None
    last_modified: str | None = None
    max_age_s: int | None = None
    status: int | None = None
    robots: list[tuple[str, int | None, str]] = field(default_factory=list)


def describe(provider: str, exc: Exception) -> str:
    name = PROVIDER_NAMES.get(provider, provider)
    if isinstance(exc, RateLimited):
        if exc.backoff:
            return f"{name} asked us to slow down; not asking again for {_wait(exc.wait_ms)}"
        return f"{name} is rate-limited right now; try again in {_wait(exc.wait_ms)}"
    if isinstance(exc, FetchError):
        return f"{name} could not be reached ({exc})"
    if isinstance(exc, AdapterError):
        return f"{name} sent a reply that could not be read ({exc})"
    return f"{name} failed ({type(exc).__name__}: {exc})"


def _wait(ms: int) -> str:
    s = max(1, round(ms / 1000))
    return f"{s} s" if s < 90 else f"{round(s / 60)} min"


class FetchPipeline:
    def __init__(self, http: HttpClient, db: Database, *, s2_api_key: str | None = None,
                 tavily_api_key: str | None = None, usage: Callable[..., None] | None = None,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.http = http
        self.db = db
        self.s2_api_key = s2_api_key
        self._tavily_api_key = tavily_api_key
        self.usage = usage  # each search is logged as one credit (the shell's usage display)
        self.now = now
        self._pool: ThreadPoolExecutor | None = None  # reused threads keep one limiter connection each

    def close(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=True)
            self._pool = None
        self.http.close()
        self.http.limiter.close()

    # -- search (on demand) ----------------------------------------------------

    def search_papers(self, query: str, *, limit: int = 25, providers: tuple[str, ...] = PROVIDERS,
                      terms: Sequence[str] | None = None) -> list[ProviderResult]:
        """Ask each provider once, in parallel (different hosts, separate limits).

        `terms`: arXiv must match every term instead of the whole query as one phrase (Semantic Scholar ranks
        by keywords anyway and gets the query as written).
        """
        tasks = {"arxiv": lambda: self._arxiv(query, limit, terms),
                 "semantic_scholar": lambda: self._semantic_scholar(query, min(limit, 20))}
        chosen = [p for p in providers if p in tasks]
        if len(chosen) == 1:
            return [self._run(chosen[0], tasks[chosen[0]])]
        futures = [self._executor().submit(self._run, p, tasks[p]) for p in chosen]
        return [f.result() for f in futures]

    def search_classics(self, query: str, *, until_year: int, min_citations: int,
                        limit: int = 20) -> ProviderResult:
        """Semantic Scholar's older, widely cited papers on a topic (one request; `archive`)."""

        def task() -> list[SourceDocument]:
            params = semantic_scholar.classic_params(query, until_year, min_citations, limit)
            res = self.http.get(semantic_scholar.SEARCH_URL, params=params,
                                headers=semantic_scholar.headers(self.s2_api_key), max_wait_ms=6_000)
            return semantic_scholar.parse_search(res.text)

        return self._run("semantic_scholar", task)

    def _run(self, provider: str, task: Callable[[], list[SourceDocument]]) -> ProviderResult:
        try:
            return ProviderResult(provider, task())
        except (RateLimited, FetchError, AdapterError) as exc:
            return ProviderResult(provider, problem=describe(provider, exc))

    def _arxiv(self, query: str, limit: int, terms: Sequence[str] | None = None) -> list[SourceDocument]:
        res = self.http.get(arxiv.API_URL, params=arxiv.search_params(query, limit, terms))
        return arxiv.parse_api(res.text)

    def _semantic_scholar(self, query: str, limit: int) -> list[SourceDocument]:
        res = self.http.get(semantic_scholar.SEARCH_URL, params=semantic_scholar.search_params(query, limit),
                            headers=semantic_scholar.headers(self.s2_api_key), max_wait_ms=6_000)
        return semantic_scholar.parse_search(res.text)

    # -- concept lookups (P3) ---------------------------------------------------------

    def lookup_concept(self, name: str) -> list[wikidata.WikidataItem]:
        """Wikidata items whose label or alias matches the name, best first (two requests)."""
        hits = wikidata.parse_search(self.http.get(wikidata.API_URL, params=wikidata.search_params(name),
                                                   max_wait_ms=6_000).text)
        if not hits:
            return []
        ids = [qid for qid, _ in hits]
        res = self.http.get(wikidata.API_URL, params=wikidata.entity_params(ids),
                            max_wait_ms=WIKIMEDIA_INTERVAL_MS + 2_000)
        return wikidata.parse_entities(res.text, dict(hits))

    def lookup_concept_async(self, name: str) -> Future:
        """Start a lookup in the background (it overlaps with the paper searches)."""
        return self._executor().submit(self.lookup_concept, name)

    def wikipedia_redirects(self, title: str, max_wait_ms: int = 1_500) -> list[str]:
        """Other names of an article; skipped (RateLimited) rather than waited for when the slot is not free."""
        res = self.http.get(wikipedia.API_URL, params=wikipedia.redirect_params(title), max_wait_ms=max_wait_ms)
        return wikipedia.parse_redirects(res.text)

    # -- prerequisite graph (P5) --------------------------------------------------------

    def concept_graph_data(self, qid: str, title: str | None) -> tuple[dict | None, list[str], str]:
        """(Wikidata entity with its statements, titles its Wikipedia article links to, the article's lead).

        Two requests on two hosts (a third or fourth only for articles with more than 500 links)."""
        wait = WIKIMEDIA_INTERVAL_MS + 2_000
        res = self.http.get(wikidata.API_URL, params=wikidata.claims_params([qid]), max_wait_ms=wait)
        entity = wikidata.parse_claims(res.text).get(qid)
        titles: list[str] = []
        intro = ""
        if title:
            params: dict = wikipedia.links_params(title)
            for _ in range(MAX_LINK_PAGES):
                more, lead, cont = wikipedia.parse_links(
                    self.http.get(wikipedia.API_URL, params=params, max_wait_ms=wait).text)
                titles += more
                intro = intro or lead
                if not cont:
                    break
                params = {**params, **cont}
        return entity, titles, intro

    def wikipedia_intro(self, title: str) -> str:
        """The lead of a Wikipedia article as plain text (one request)."""
        params = {**wikipedia.links_params(title), "prop": "extracts"}
        _, lead, _ = wikipedia.parse_links(self.http.get(wikipedia.API_URL, params=params,
                                                         max_wait_ms=WIKIMEDIA_INTERVAL_MS + 2_000).text)
        return lead

    @property
    def can_search_web(self) -> bool:
        return bool(self._tavily_api_key)

    def search_web(self, query: str, max_results: int = WEB_RESULTS, *,
                   exclude_wikipedia: bool = True) -> list[tavily.WebResult]:
        """One Tavily basic search (one credit). Raises FetchError (with the status) or RateLimited."""
        if not self._tavily_api_key:
            return []
        body = tavily.search_body(query, max_results, exclude_wikipedia=exclude_wikipedia)
        started = time.perf_counter()
        res = self.http.post(tavily.SEARCH_URL, json=body,
                             headers=tavily.headers(self._tavily_api_key), max_wait_ms=TAVILY_INTERVAL_MS + 5_000)
        if self.usage is not None:
            with suppress(Exception):  # the log must never break a search
                self.usage(command="search_web", status="ok", model=tavily.SEARCH_MODEL,
                           latency_ms=int((time.perf_counter() - started) * 1000))
        return tavily.parse_search(res.text)

    def _executor(self) -> ThreadPoolExecutor:
        if self._pool is None:
            self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="fetch")
        return self._pool

    # -- images for `doc` (P9) ---------------------------------------------------------------

    def fetch_image(self, url: str, seconds: float = 6.0) -> bytes:
        """The bytes of a source's image, fetched like any page: robots.txt, the host's limit, the fetch log.
        Everything (robots.txt, waiting for the host, the download) fits in `seconds`; the body is read only up to
        IMAGE_MAX_BYTES. Raises ImageUnavailable with the reason."""
        deadline = time.monotonic() + seconds
        host = urlsplit(url).hostname or ""
        if urlsplit(url).scheme not in ("http", "https") or not host:
            raise ImageUnavailable("not a web address")
        if seconds <= 0:
            raise ImageUnavailable("out of time")
        if not self.robots_rules(url, time_left_s=seconds).allows(url):
            raise ImageUnavailable(f"the robots.txt of {host} does not allow it")
        left = deadline - time.monotonic()
        if left <= 0:
            raise ImageUnavailable(f"{host}: out of time")
        try:
            res = self.http.get(url, headers={"Accept": IMAGE_ACCEPT}, max_wait_ms=int(left * 1000),
                                timeout_s=left, max_bytes=IMAGE_MAX_BYTES)
        except TooLarge as exc:
            raise ImageUnavailable(f"the image from {host} is {exc.args[0].split(': ', 1)[-1]}") from exc
        except FetchError as exc:
            raise ImageUnavailable(str(exc)) from exc
        except RateLimited as exc:
            raise ImageUnavailable(describe(host, exc)) from exc
        kind = res.headers.get("content-type", "").split(";")[0].strip().lower()
        if not kind.startswith("image/") or not res.content:
            raise ImageUnavailable(f"{host} did not send an image")
        return res.content

    # -- robots.txt ----------------------------------------------------------------------

    def fetch_robots(self, url: str, time_left_s: float | None = None) -> tuple[str, int | None, str]:
        """(host, status, body) of the site's robots.txt; status None when it could not be reached (or not within
        `time_left_s`)."""
        host = urlsplit(url).hostname or ""
        wait_ms = 10_000 if time_left_s is None else max(0, min(10_000, int(time_left_s * 1000)))
        try:
            res = self.http.get(robots.robots_url(url), max_wait_ms=wait_ms, timeout_s=time_left_s)
            return host, res.status, res.text
        except FetchError as exc:
            return host, exc.status, ""
        except RateLimited:
            return host, None, ""

    def robots_rules(self, url: str, max_age_s: int = robots.MAX_AGE_S, *,
                     time_left_s: float | None = None) -> robots.Rules:
        """Cached rules for the URL's host (fetched and stored when missing or older than a day)."""
        host = urlsplit(url).hostname or ""
        cached = fetch_state.robots_get(self.db.conn, host, max_age_s)
        if cached is not None:
            return robots.Rules(*cached)
        host, status, body = self.fetch_robots(url, time_left_s)
        if status is not None or time_left_s is None:  # a check cut short by its time limit is not remembered
            self._store_robots(host, status, body)
        return robots.Rules(status, body)

    def _store_robots(self, host: str, status: int | None, body: str) -> None:
        rules = robots.Rules(status, body)
        fetch_state.robots_put(self.db.conn, host, status, body, rules.crawl_delay_ms())

    # -- followed sources (scheduled) ----------------------------------------------

    def poll_due(self, *, now: datetime | None = None, only: set[str] | None = None) -> PollReport:
        """Poll every active source that is due: hosts in parallel, each host's sources in turn."""
        now = now or self.now()
        report = PollReport()
        conn = self.db.conn
        due = [s for s in fetch_state.due_sources(conn, scheduler.iso(now)) if only is None or s.name in only]
        report.due = len(due)
        groups: dict[str, list[fetch_state.SourceRow]] = {}
        for src in due:
            if src.kind not in BUILT_KINDS:
                report.skipped.append(src.name)
                continue
            groups.setdefault(limit_key(src.host), []).append(src)
        if not groups:
            return report
        cached = {}
        for sources in groups.values():
            for src in sources:
                host = urlsplit(src.url).hostname or ""
                if src.kind in SITE_KINDS and host not in cached:
                    hit = fetch_state.robots_get(conn, host, robots.MAX_AGE_S)
                    cached[host] = robots.Rules(*hit) if hit is not None else None
        work = list(groups.values())
        if len(work) == 1:
            results = [self._poll_group(work[0], cached)]
        else:
            pool = self._executor()
            results = [f.result() for f in [pool.submit(self._poll_group, g, cached) for g in work]]
        for polled in (p for group in results for p in group):
            self._record(polled, now, report)
        return report

    def _poll_group(self, sources: list[fetch_state.SourceRow],
                    cached: dict[str, robots.Rules | None]) -> list[_Polled]:
        out = []
        for src in sources:
            polled = _Polled(src)
            out.append(polled)
            try:
                if src.kind in SITE_KINDS:
                    host = urlsplit(src.url).hostname or ""
                    rules = cached.get(host)
                    if rules is None:
                        polled.robots = self.fetch_robots(src.url)
                        rules = robots.Rules(polled.robots[1], polled.robots[2])
                        cached[host] = rules
                    if rules.unreachable:
                        raise FetchError(host, "robots.txt could not be read; trying again later", rules.status)
                    if not rules.allows(src.url):
                        polled.blocked = True
                        continue
                params = wordpress.posts_params() if src.kind == "wordpress" else None
                polled.result = self.http.get(src.url, params=params, etag=src.etag,
                                              last_modified=src.last_modified, max_wait_ms=10_000)
                if not polled.result.not_modified:
                    polled.documents = self._parse(src, polled.result.text)
            except (RateLimited, FetchError) as exc:
                polled.error = exc
            except AdapterError as exc:
                polled.parse_error = exc
        return out

    @staticmethod
    def _parse(src: fetch_state.SourceRow, text: str) -> list[SourceDocument]:
        if src.kind == "arxiv_rss":
            return arxiv.parse_rss(text)
        if src.kind == "hf_daily_papers":
            return hf_papers.parse(text)
        if src.kind == "wordpress":
            return wordpress.parse_posts(text, src.name)
        return feeds.parse(text, publisher=src.name, base_url=src.site_url).documents

    def _record(self, polled: _Polled, now: datetime, report: PollReport) -> None:
        conn, src = self.db.conn, polled.source
        if polled.robots is not None:
            self._store_robots(*polled.robots)
        if polled.blocked:
            fetch_state.record_poll(conn, src.id, status=None, next_poll_at=scheduler.iso(
                scheduler.next_poll(now, src.poll_interval_s)), etag=None, last_modified=None, failed=False)
            report.blocked.append(src.name)
            report.problems.append(f"{src.name}: its robots.txt does not allow fetching the feed; skipped")
            return
        if polled.error is not None:
            exc = polled.error
            wait_s = exc.wait_ms / 1000 if isinstance(exc, RateLimited) else None
            fetch_state.record_poll(conn, src.id, status=getattr(exc, "status", None),
                                    next_poll_at=scheduler.iso(scheduler.next_retry(
                                        now, src.poll_interval_s, src.failure_count + 1, wait_s)),
                                    etag=None, last_modified=None, failed=True)
            report.problems.append(describe(src.name, exc))
            if isinstance(exc, FetchError) and exc.status is None and not isinstance(exc, TooLarge):
                report.unanswered += 1
            return
        res = polled.result
        next_at = scheduler.iso(scheduler.next_poll(now, src.poll_interval_s, res.max_age_s()))
        if res.not_modified:
            fetch_state.record_poll(conn, src.id, status=304, next_poll_at=next_at, etag=None,
                                    last_modified=None, failed=False)
            report.not_modified.append(src.name)
            return
        if polled.parse_error is not None:
            fetch_state.record_poll(conn, src.id, status=res.status, next_poll_at=next_at, etag=None,
                                    last_modified=None, failed=True)
            report.problems.append(describe(src.name, polled.parse_error))
            return
        fetch_state.record_poll(conn, src.id, status=res.status, next_poll_at=next_at, etag=res.etag,
                                last_modified=res.last_modified, failed=False)
        report.polled.append(src.name)
        report.documents.extend((src.id, d) for d in polled.documents)

    # -- source add (discovery) ---------------------------------------------------------

    def discover(self, text: str) -> Discovery:
        """Find the feed for a site, a feed URL or a preset name (PLAN.md §4.2). Fetches each URL once."""
        preset = discovery.preset(text)
        url = preset[1] if preset else discovery.normalize_site(text)
        found = Discovery(name=preset[0] if preset else "", kind="", url="", site_url=url,
                          host=urlsplit(url).hostname or "", documents=[])
        rules: dict[str, robots.Rules] = {}

        def allowed(target: str) -> bool:
            host = urlsplit(target).hostname or ""
            if host not in rules:
                cached = fetch_state.robots_get(self.db.conn, host, robots.MAX_AGE_S)
                if cached is None:
                    fetched = self.fetch_robots(target)
                    found.robots.append(fetched)
                    self._store_robots(*fetched)  # kept even if no feed is found
                    cached = (fetched[1], fetched[2])
                rules[host] = robots.Rules(*cached)
            if rules[host].unreachable:
                raise DiscoveryError(f"{host} did not answer for its robots.txt; try again later.")
            return rules[host].allows(target)

        def get(target: str, params: dict | None = None):
            try:
                return self.http.get(target, params=params, max_wait_ms=6_000)
            except FetchError as exc:
                if exc.status is not None and 400 <= exc.status < 500:
                    return None
                raise DiscoveryError(f"{exc}") from exc
            except RateLimited as exc:
                raise DiscoveryError(describe(found.host, exc)) from exc

        def try_feed(target: str, page=None) -> bool:
            if not allowed(target):
                raise DiscoveryError(f"The robots.txt of {urlsplit(target).hostname} does not allow fetching "
                                     f"{target}, so it is not followed.")
            res = page or get(target)
            if res is None or not feeds.looks_like_feed(res.text):
                return False
            try:
                feed = feeds.parse(res.text, base_url=found.site_url)
            except AdapterError:
                return False
            found.name = found.name or feed.title
            found.kind, found.url = feed.kind, res.url  # the final URL, after redirects
            found.documents = feed.documents
            found.etag, found.last_modified, found.max_age_s, found.status = (
                res.etag, res.last_modified, res.max_age_s(), res.status)
            if feed.link and feed.link.startswith("http") and not preset:
                found.site_url = feed.link
            return True

        if not allowed(url):
            raise DiscoveryError(f"The robots.txt of {found.host} does not allow fetching {url}.")
        page = get(url)
        if page is None:
            raise DiscoveryError(f"{url} was not found.")
        if try_feed(url, page):
            return found
        for link in discovery.feed_links(page.text, page.url)[:3]:
            if try_feed(link):
                return found
        for candidate in discovery.candidate_urls(url):
            if candidate != url and try_feed(candidate):
                return found
        api = wordpress.posts_url(url)
        if allowed(api):
            res = get(api, wordpress.posts_params(10))
            if res is not None:
                try:
                    docs = wordpress.parse_posts(res.text, found.name or found.host)
                except AdapterError:
                    docs = []
                if docs:
                    found.kind, found.url, found.documents, found.status = "wordpress", api, docs, res.status
                    found.name = found.name or found.host.removeprefix("www.")
                    return found
        raise DiscoveryError(f"No RSS or Atom feed or WordPress API was found at {url}.")

    # -- the source registry -------------------------------------------------------------

    def follow(self, found: Discovery, interval_s: int = NEW_SOURCE_INTERVAL_S) -> int:
        """Start following a discovered source; it was just fetched, so its next poll is one interval away."""
        now = self.now()
        name = found.name.strip() or found.host
        other = fetch_state.source_by_name(self.db.conn, name)
        if other is not None and other["url"] != found.url:
            name = f"{name} ({found.host})"
        return fetch_state.add_source(
            self.db.conn, name=name[:80], kind=found.kind, url=found.url, site_url=found.site_url,
            host=urlsplit(found.url).hostname or found.host, poll_interval_s=interval_s,
            next_poll_at=scheduler.iso(scheduler.next_poll(now, interval_s, found.max_age_s)),
            etag=found.etag, last_modified=found.last_modified, status=found.status)

    def followed(self, url: str):
        row = fetch_state.source_by_url(self.db.conn, url)
        return row if row is not None and row["state"] != "removed" else None

    def source_named(self, name: str):
        row = fetch_state.source_by_name(self.db.conn, name)
        return row if row is not None and row["state"] != "removed" else None

    def unfollow(self, source_id: int) -> None:
        fetch_state.remove_source(self.db.conn, source_id)

    def sources(self) -> list:
        return fetch_state.list_sources(self.db.conn)

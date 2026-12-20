"""FetchPipeline: the single entry point for fetching (docs/API_FLOW.md §3.3).

Every request goes through: limiter slot → conditional GET → adapter →
normalized SourceDocuments. Storing them (deduplication against the database,
chunks, vectors, path links) is the Knowledge API's job.

Phase 2 builds the paper sources (arXiv, Semantic Scholar, Hugging Face Daily
Papers). Blog feeds, `robots.txt` and `source add` discovery come in Phase 4.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime

from vectorscout.fetch import scheduler
from vectorscout.fetch.adapters import arxiv, hf_papers, semantic_scholar
from vectorscout.fetch.adapters.base import AdapterError, SourceDocument
from vectorscout.fetch.http import FetchError, HttpClient
from vectorscout.fetch.limiter import RateLimited
from vectorscout.storage.db import Database
from vectorscout.storage.repos import fetch_state

PROVIDERS = ("arxiv", "semantic_scholar")
PROVIDER_NAMES = {"arxiv": "arXiv", "semantic_scholar": "Semantic Scholar"}
BUILT_KINDS = {"arxiv_rss", "hf_daily_papers"}  # rss, atom and wordpress feeds arrive in Phase 4

ARXIV_INTERVAL_MS = 3000
S2_INTERVAL_MS = 3000
S2_INTERVAL_WITH_KEY_MS = 1000


def limit_intervals(s2_api_key: str | None) -> dict[str, int]:
    """Published limits, applied to `host_limits` on first use (they can change; see PLAN.md §4.3)."""
    return {
        "arxiv.org": ARXIV_INTERVAL_MS,
        semantic_scholar.HOST: S2_INTERVAL_WITH_KEY_MS if s2_api_key else S2_INTERVAL_MS,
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
    problems: list[str] = field(default_factory=list)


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
                 now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.http = http
        self.db = db
        self.s2_api_key = s2_api_key
        self.now = now
        self._pool: ThreadPoolExecutor | None = None  # reused threads keep one limiter connection each

    def close(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=True)
            self._pool = None
        self.http.close()
        self.http.limiter.close()

    # -- search (on demand) ----------------------------------------------------

    def search_papers(self, query: str, *, limit: int = 25,
                      providers: tuple[str, ...] = PROVIDERS) -> list[ProviderResult]:
        """Ask each provider once, in parallel (different hosts, separate limits)."""
        tasks = {"arxiv": lambda: self._arxiv(query, limit),
                 "semantic_scholar": lambda: self._semantic_scholar(query, min(limit, 20))}
        chosen = [p for p in providers if p in tasks]
        if len(chosen) == 1:
            return [self._run(chosen[0], tasks[chosen[0]])]
        if self._pool is None:
            self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="fetch")
        futures = [self._pool.submit(self._run, p, tasks[p]) for p in chosen]
        return [f.result() for f in futures]

    def _run(self, provider: str, task: Callable[[], list[SourceDocument]]) -> ProviderResult:
        try:
            return ProviderResult(provider, task())
        except (RateLimited, FetchError, AdapterError) as exc:
            return ProviderResult(provider, problem=describe(provider, exc))

    def _arxiv(self, query: str, limit: int) -> list[SourceDocument]:
        res = self.http.get(arxiv.API_URL, params=arxiv.search_params(query, limit))
        return arxiv.parse_api(res.text)

    def _semantic_scholar(self, query: str, limit: int) -> list[SourceDocument]:
        res = self.http.get(semantic_scholar.SEARCH_URL, params=semantic_scholar.search_params(query, limit),
                            headers=semantic_scholar.headers(self.s2_api_key), max_wait_ms=6_000)
        return semantic_scholar.parse_search(res.text)

    # -- followed sources (scheduled) ----------------------------------------------

    def poll_due(self, *, now: datetime | None = None, only: set[str] | None = None) -> PollReport:
        """Poll every active source that is due. Sources of kinds not built yet are left for later."""
        now = now or self.now()
        report = PollReport()
        conn = self.db.conn
        for src in fetch_state.due_sources(conn, scheduler.iso(now)):
            if only is not None and src.name not in only:
                continue
            if src.kind not in BUILT_KINDS:
                report.skipped.append(src.name)
                continue
            try:
                res = self.http.get(src.url, etag=src.etag, last_modified=src.last_modified, max_wait_ms=10_000)
            except (RateLimited, FetchError) as exc:
                wait_s = exc.wait_ms / 1000 if isinstance(exc, RateLimited) else None
                fetch_state.record_poll(conn, src.id, status=getattr(exc, "status", None),
                                        next_poll_at=scheduler.iso(scheduler.next_retry(
                                            now, src.poll_interval_s, src.failure_count + 1, wait_s)),
                                        etag=None, last_modified=None, failed=True)
                report.problems.append(describe(src.name, exc))
                continue
            next_at = scheduler.iso(scheduler.next_poll(now, src.poll_interval_s, res.max_age_s()))
            if res.not_modified:
                fetch_state.record_poll(conn, src.id, status=304, next_poll_at=next_at, etag=None,
                                        last_modified=None, failed=False)
                report.not_modified.append(src.name)
                continue
            try:
                docs = arxiv.parse_rss(res.text) if src.kind == "arxiv_rss" else hf_papers.parse(res.text)
            except AdapterError as exc:
                fetch_state.record_poll(conn, src.id, status=res.status, next_poll_at=next_at, etag=None,
                                        last_modified=None, failed=True)
                report.problems.append(describe(src.name, exc))
                continue
            fetch_state.record_poll(conn, src.id, status=res.status, next_poll_at=next_at, etag=res.etag,
                                    last_modified=res.last_modified, failed=False)
            report.polled.append(src.name)
            report.documents.extend((src.id, d) for d in docs)
        return report

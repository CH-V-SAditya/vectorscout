"""HTTP for every source request: limiter slot, conditional GET, backoff, fetch log.

PLAN.md §4.3: a clear, generic user agent (a contact only if the user sets
one); `If-None-Match` / `If-Modified-Since`; on 429 or 503, honour
`Retry-After` or back off exponentially, and stop asking that host until the
backoff ends.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx

from vectorscout import __version__
from vectorscout.fetch.limiter import HostLimiter, RateLimited
from vectorscout.fetch.normalize import limit_key

DEFAULT_TIMEOUT = httpx.Timeout(15.0, connect=5.0)


class FetchError(Exception):
    """A request failed (network error, timeout, or an unexpected status)."""

    def __init__(self, host: str, message: str, status: int | None = None) -> None:
        self.host, self.status = host, status
        super().__init__(f"{host}: {message}")


@dataclass
class FetchResult:
    url: str
    status: int
    text: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    not_modified: bool = False
    content: bytes = field(default=b"", repr=False)  # the raw body (images; text sources use `text`)

    @property
    def etag(self) -> str | None:
        return self.headers.get("etag")

    @property
    def last_modified(self) -> str | None:
        return self.headers.get("last-modified")

    def max_age_s(self) -> int | None:
        for part in self.headers.get("cache-control", "").split(","):
            name, _, value = part.strip().partition("=")
            if name.lower() == "max-age" and value.isdigit():
                return int(value)
        return None


def user_agent(contact: str | None = None) -> str:
    """Wikimedia's format: name/version (comment; contact) library/version. Contact only if the user set one."""
    inside = f"research reading tool; {contact}" if contact else "research reading tool"
    return f"VectorScout/{__version__} ({inside}) httpx/{httpx.__version__}"


def retry_after_seconds(value: str | None, now: float | None = None) -> float | None:
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value).timestamp()
    except (TypeError, ValueError):
        return None
    return max(0.0, when - (now if now is not None else time.time()))


LogSink = Callable[..., None]


class HttpClient:
    def __init__(
        self,
        limiter: HostLimiter,
        *,
        contact: str | None = None,
        transport: httpx.BaseTransport | None = None,
        log: LogSink | None = None,
        timeout: httpx.Timeout = DEFAULT_TIMEOUT,
    ) -> None:
        self.limiter = limiter
        self.log = log
        self._client = httpx.Client(
            headers={"User-Agent": user_agent(contact), "Accept-Encoding": "gzip, deflate"},
            timeout=timeout,
            follow_redirects=True,
            transport=transport,
            limits=httpx.Limits(max_connections=4, max_keepalive_connections=4),
        )

    def close(self) -> None:
        self._client.close()

    def get(
        self,
        url: str,
        *,
        params: dict | None = None,
        headers: dict[str, str] | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
        max_wait_ms: int = 15_000,
    ) -> FetchResult:
        send_headers = dict(headers or {})
        if etag:
            send_headers["If-None-Match"] = etag
        if last_modified:
            send_headers["If-Modified-Since"] = last_modified
        return self._send("GET", url, params=params, headers=send_headers, max_wait_ms=max_wait_ms)

    def post(self, url: str, *, json: dict, headers: dict[str, str] | None = None,
             max_wait_ms: int = 15_000) -> FetchResult:
        """A JSON POST (search APIs). Credentials go in `headers`, which are never logged."""
        return self._send("POST", url, json=json, headers=dict(headers or {}), max_wait_ms=max_wait_ms)

    def _send(self, method: str, url: str, *, headers: dict[str, str], max_wait_ms: int,
              params: dict | None = None, json: dict | None = None) -> FetchResult:
        host = urlsplit(url).hostname or url
        key = limit_key(host)
        with self.limiter.slot(key, max_wait_ms=max_wait_ms):
            started = time.perf_counter()
            try:
                resp = self._client.request(method, url, params=params, json=json, headers=headers)
            except httpx.TimeoutException as exc:
                self._log(host, url, None, f"timeout: {exc}", 0, False, started)
                raise FetchError(host, "timed out") from exc
            except httpx.HTTPError as exc:
                self._log(host, url, None, f"{type(exc).__name__}: {exc}", 0, False, started)
                raise FetchError(host, f"network error ({type(exc).__name__})") from exc
            full_url = str(resp.request.url)
            self._log(host, full_url, resp.status_code, None, len(resp.content), resp.status_code == 304, started)

        if resp.status_code in (429, 503):
            wait = self.limiter.backoff(key, retry_after_seconds(resp.headers.get("retry-after")))
            raise RateLimited(key, wait, backoff=True)
        binary = resp.headers.get("content-type", "").lower().startswith("image/")
        result = FetchResult(full_url, resp.status_code,
                             "" if resp.status_code == 304 or binary else resp.text,
                             {k.lower(): v for k, v in resp.headers.items()}, resp.status_code == 304,
                             resp.content if binary else b"")
        if resp.status_code == 304 or 200 <= resp.status_code < 300:
            self.limiter.succeeded(key)
            return result
        raise FetchError(host, f"HTTP {resp.status_code}", resp.status_code)

    def _log(self, host: str, url: str, status: int | None, error: str | None, size: int, not_modified: bool,
             started: float) -> None:
        if self.log is None:
            return
        with suppress(Exception):  # the log must never break a fetch
            self.log(host=host, url=url, status=status, error=error, size=size, not_modified=not_modified,
                     duration_ms=int((time.perf_counter() - started) * 1000))

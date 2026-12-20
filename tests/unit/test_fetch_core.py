"""Phase 2: normalizing, the persisted rate limiter, backoff and scheduling (PLAN.md §4)."""

from __future__ import annotations

import subprocess
import sys
import textwrap
from datetime import UTC, datetime, timedelta

import pytest

from vectorscout.fetch import scheduler
from vectorscout.fetch.http import retry_after_seconds, user_agent
from vectorscout.fetch.limiter import HostLimiter, RateLimited
from vectorscout.fetch.normalize import (
    arxiv_id,
    canonical_url,
    content_hash,
    html_to_text,
    iso_utc,
    limit_key,
)
from vectorscout.storage.db import Database
from vectorscout.storage.repos import fetch_state

from conftest import FakeClock


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "v.db")
    _ = database.conn  # open and migrate
    yield database
    database.close()


def limiter_for(db, clock: FakeClock, **kw) -> HostLimiter:
    return HostLimiter(db.path, clock_ms=clock, sleep=clock.sleep, jitter_ms=lambda: 0, **kw)


# -- normalizing ------------------------------------------------------------------


@pytest.mark.parametrize("raw, expected", [
    ("http://arxiv.org/abs/2407.15508v3", "https://arxiv.org/abs/2407.15508"),
    ("https://arxiv.org/pdf/2407.15508v1", "https://arxiv.org/abs/2407.15508"),
    ("https://export.arxiv.org/abs/hep-th/9901001v2", "https://arxiv.org/abs/hep-th/9901001"),
    ("HTTP://Example.COM/post/?utm_source=x&id=3#top", "https://example.com/post?id=3"),
    ("https://example.com/", "https://example.com/"),
])
def test_canonical_urls(raw, expected):
    assert canonical_url(raw) == expected


def test_arxiv_ids_and_limit_keys():
    assert arxiv_id("oai:arXiv.org:2612.00001v1") == "2612.00001"
    assert arxiv_id("no id here") is None
    for host in ("export.arxiv.org", "rss.arxiv.org", "arxiv.org", "ARXIV.ORG"):
        assert limit_key(host) == "arxiv.org", "every arXiv host shares one queue"
    assert limit_key("api.semanticscholar.org") == "api.semanticscholar.org"


def test_dates_and_text():
    assert iso_utc("2024-07-22T09:45:16Z") == "2024-07-22T09:45:16.000Z"
    assert iso_utc("Mon, 21 Dec 2026 00:00:00 -0500") == "2026-12-21T05:00:00.000Z"
    assert iso_utc("not a date") is None
    assert html_to_text("<p>A &amp; B</p><script>x()</script><p>C</p>") == "A & B C"
    assert content_hash("Title", "Some  text") == content_hash("title", "some text")


def test_user_agent_is_generic_unless_a_contact_is_set():
    assert "VectorScout/" in user_agent()
    assert "@" not in user_agent()
    assert "(research reading tool; me@example.org)" in user_agent("me@example.org")
    assert user_agent().endswith(f"httpx/{__import__('httpx').__version__}")


def test_retry_after_parses_seconds_and_dates():
    assert retry_after_seconds("120") == 120
    assert retry_after_seconds("Wed, 21 Oct 2026 07:28:00 GMT", now=datetime(2026, 10, 21, 7, 27, tzinfo=UTC)
                               .timestamp()) == 60
    assert retry_after_seconds("soon") is None


# -- limiter ---------------------------------------------------------------------


def test_arxiv_requests_are_at_least_3_seconds_apart(db, clock):
    limiter = limiter_for(db, clock, intervals={"arxiv.org": 3000})
    starts = []
    for _ in range(4):
        with limiter.slot("arxiv.org"):
            starts.append(clock())
            clock.advance(0.4)  # the request itself takes time
    gaps = [b - a for a, b in zip(starts, starts[1:], strict=False)]
    assert all(g >= 3000 for g in gaps), gaps
    limiter.close()


def test_one_connection_per_host(db, clock):
    """While a request is in flight, a second one for the same host waits (one connection)."""
    limiter = limiter_for(db, clock, intervals={"h": 0})
    other = limiter_for(db, clock, intervals={"h": 0})  # a second shell on the same database
    with limiter.slot("h"):
        got = fetch_state.reserve(other.conn, "h", clock())
        assert not got.granted
        with pytest.raises(RateLimited), other.slot("h", max_wait_ms=0):
            pass
    with other.slot("h"):
        pass
    limiter.close()
    other.close()


def test_a_crashed_request_does_not_block_the_host_forever(db, clock):
    conn = db.conn
    fetch_state.ensure_host(conn, "h", 100)
    assert fetch_state.reserve(conn, "h", clock()).granted  # never released: the process "crashed"
    clock.advance(30)
    assert not fetch_state.reserve(conn, "h", clock()).granted
    clock.advance(31)
    assert fetch_state.reserve(conn, "h", clock()).granted


def test_retry_after_is_honoured_and_blocks_the_host(db, clock):
    limiter = limiter_for(db, clock)
    wait = limiter.backoff("api.semanticscholar.org", retry_after_s=120)
    assert wait == 120_000
    with pytest.raises(RateLimited) as err, limiter.slot("api.semanticscholar.org"):
        pass
    assert err.value.backoff and err.value.wait_ms == 120_000
    clock.advance(121)
    with limiter.slot("api.semanticscholar.org"):
        pass
    limiter.close()


def test_backoff_doubles_then_caps_and_success_resets(db, clock):
    limiter = limiter_for(db, clock)
    waits = [limiter.backoff("h", None) for _ in range(12)]
    assert waits[:4] == [60_000, 120_000, 240_000, 480_000]
    assert max(waits) == 6 * 3600 * 1000
    limiter.succeeded("h")
    assert fetch_state.host_row(db.conn, "h")["backoff_level"] == 0
    limiter.close()


def test_limiter_holds_across_two_processes(tmp_path):
    """Two processes share one database and hammer one host: starts never come closer than its interval."""
    path = tmp_path / "v.db"
    Database(path).conn.close()
    script = textwrap.dedent(f"""
        import sys, time
        from vectorscout.fetch.limiter import HostLimiter
        lim = HostLimiter(r"{path}", intervals={{"shared.example": 250}})
        out = []
        for _ in range(5):
            with lim.slot("shared.example", max_wait_ms=60_000):
                out.append(time.time())
                time.sleep(0.02)
        print(" ".join(repr(t) for t in out))
    """)
    procs = [subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True) for _ in range(2)]
    starts = sorted(float(t) for p in procs for t in p.communicate(timeout=60)[0].split())
    assert len(starts) == 10
    gaps = [b - a for a, b in zip(starts, starts[1:], strict=False)]
    assert min(gaps) >= 0.25 - 0.005, gaps  # 5 ms tolerance for clock granularity


# -- scheduler -------------------------------------------------------------------


def test_next_poll_respects_interval_cache_time_and_the_hourly_floor():
    now = datetime(2026, 12, 20, tzinfo=UTC)
    assert scheduler.next_poll(now, 86_400) == now + timedelta(days=1)
    assert scheduler.next_poll(now, 3600, max_age_s=4 * 3600) == now + timedelta(hours=4)
    assert scheduler.next_poll(now, 60) == now + timedelta(hours=1)
    assert scheduler.next_retry(now, 86_400, failures=1) == now + timedelta(hours=2)
    assert scheduler.next_retry(now, 86_400, failures=9) == now + timedelta(hours=6)
    assert scheduler.next_retry(now, 86_400, failures=1, wait_s=30) == now + timedelta(hours=1)

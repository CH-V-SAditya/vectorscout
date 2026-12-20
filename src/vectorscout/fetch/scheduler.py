"""Which sources are due, and when each may be polled next (PLAN.md §4.1 stage 2, §4.3)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

MIN_GAP_S = 3600  # never poll the same feed more often than hourly, whatever the user asks
MAX_RETRY_S = 6 * 3600


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def next_poll(now: datetime, interval_s: int, max_age_s: int | None = None) -> datetime:
    """After a successful poll: the source's interval, but never before its cache time or the 1-hour floor."""
    return now + timedelta(seconds=max(interval_s, max_age_s or 0, MIN_GAP_S))


def next_retry(now: datetime, interval_s: int, failures: int, wait_s: float | None = None) -> datetime:
    """After a failure: the host's backoff if known, else 1, 2, 4… hours, capped at the interval and 6 hours."""
    if wait_s is not None:
        return now + timedelta(seconds=max(wait_s, MIN_GAP_S))
    delay = min(MIN_GAP_S * 2 ** max(failures, 0), max(interval_s, MIN_GAP_S), MAX_RETRY_S)
    return now + timedelta(seconds=delay)

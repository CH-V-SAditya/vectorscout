"""The usage display at the right end of the bottom toolbar (PLAN.md §3.13).

    Gemini 48.2k tok today · Tavily 37/1000 this month

Counts come from this installation's `usage_log` only: neither Google nor
Tavily is asked, so showing them costs nothing (a key used elsewhere as well
uses more than it shows). The text is computed after each command, never on
a keystroke.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime

from vectorscout.config import Settings
from vectorscout.fetch.adapters.tavily import FREE_CREDITS
from vectorscout.storage.repos import usage

PROVIDER_LABELS = {"gemini": "Gemini", "claude": "Claude"}


def compact(n: int) -> str:
    if n < 1000:
        return str(n)
    if n < 1_000_000:
        return f"{n / 1000:.1f}k".replace(".0k", "k")
    return f"{n / 1_000_000:.1f}M".replace(".0M", "M")


def _utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def day_start(now: datetime) -> str:
    """Local midnight, as the usage log's UTC timestamp."""
    return _utc(now.replace(hour=0, minute=0, second=0, microsecond=0))


def month_start(now: datetime) -> str:
    return _utc(now.replace(day=1, hour=0, minute=0, second=0, microsecond=0))


def ai_ready(settings: Settings) -> bool:
    """Gemini needs a key; Claude can also sign in without one."""
    return settings.has_api_key or settings.ai_provider == "claude"


def usage_text(conn: sqlite3.Connection, settings: Settings, now: datetime) -> str:
    provider = PROVIDER_LABELS.get(settings.ai_provider, settings.ai_provider.title())
    if ai_ready(settings):
        model = f"{provider} {compact(usage.tokens_since(conn, day_start(now)))} tok today"
    else:
        model = "AI off"
    if settings.tavily_api_key:
        search = f"Tavily {usage.searches_since(conn, month_start(now))}/{FREE_CREDITS} this month"
    else:
        search = "Tavily off"
    return f"{model} · {search}"


def toolbar_line(left: str, right: str, width: int) -> str:
    """`left` at the start and `right` at the end of one line; the hint is cut first when space is short."""
    if width <= len(right) + 1:
        return right[-max(width - 1, 0):] if width > 1 else ""
    room = width - len(right) - 1
    if len(left) > room:
        left = left[: max(room - 1, 0)] + "…" if room > 0 else ""
    return left + " " * (width - 1 - len(left) - len(right)) + right


class UsageBar:
    def __init__(self, conn: Callable[[], sqlite3.Connection], settings: Settings,
                 now: Callable[[], datetime] = lambda: datetime.now().astimezone()) -> None:
        self._conn = conn
        self.settings = settings
        self.now = now
        self.text = ""

    def refresh(self) -> str:
        try:
            self.text = usage_text(self._conn(), self.settings, self.now())
        except sqlite3.Error:
            self.text = ""
        return self.text

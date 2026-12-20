"""The usage display in the bottom toolbar (PLAN.md §3.13): local counts, `off` states, layout."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from vectorscout.config import Settings
from vectorscout.shell.usage_bar import UsageBar, compact, day_start, month_start, toolbar_line, usage_text
from vectorscout.storage.db import Database
from vectorscout.storage.repos import usage

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 20, 10, 0, tzinfo=IST)  # 04:30 UTC


@pytest.fixture
def conn(tmp_path):
    db = Database(tmp_path / "v.db")
    yield db.conn
    db.close()


def add(conn, when: datetime, *, model: str | None, tokens: int = 0, status: str = "ok") -> None:
    usage.record(conn, command="x", status=status, latency_ms=1, model=model, input_tokens=tokens,
                 output_tokens=tokens)
    stamp = when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    conn.execute("UPDATE usage_log SET created_at = ? WHERE id = (SELECT max(id) FROM usage_log)", (stamp,))


def settings(**kw) -> Settings:
    return Settings(home=None, **({"gemini_api_key": "g", "tavily_api_key": "t"} | kw))


def test_numbers_are_compact():
    assert [compact(n) for n in (0, 999, 1000, 48_234, 1_000_000, 2_450_000)] == \
        ["0", "999", "1k", "48.2k", "1M", "2.5M"]


def test_day_and_month_start_are_local():
    assert day_start(NOW) == "2026-12-19T18:30:00.000Z", "midnight in India is 18:30 UTC the day before"
    assert month_start(NOW) == "2026-11-30T18:30:00.000Z"


def test_tokens_today_and_searches_this_month(conn):
    add(conn, NOW - timedelta(hours=1), model="gemini-3.6-flash", tokens=20_000)  # 40k today
    add(conn, NOW - timedelta(hours=9, minutes=59), model="gemini-3.6-flash", tokens=4_100)  # 00:01 local: today
    add(conn, NOW - timedelta(hours=10, minutes=1), model="gemini-3.6-flash", tokens=99_999)  # yesterday
    add(conn, NOW - timedelta(days=5), model="tavily-basic")
    add(conn, NOW - timedelta(days=1), model="tavily-basic")
    add(conn, NOW - timedelta(days=1), model="tavily-basic", status="error")  # not charged
    add(conn, NOW - timedelta(days=25), model="tavily-basic")  # last month
    add(conn, NOW, model=None)  # a command step: no model, no tokens
    assert usage_text(conn, settings(), NOW) == "Gemini 48.2k tok today · Tavily 2/1000 this month"


def test_off_states(conn):
    assert usage_text(conn, settings(gemini_api_key=None, tavily_api_key=None), NOW) == "AI off · Tavily off"
    claude = settings(ai_provider="claude", gemini_api_key=None)
    assert usage_text(conn, claude, NOW).startswith("Claude 0 tok today"), "Claude can sign in without a key"


def test_the_bar_puts_usage_at_the_right_and_cuts_the_hint_first():
    line = toolbar_line("learn <concept>", "Gemini 1k tok today", 50)
    assert len(line) == 49 and line.startswith("learn <concept>") and line.endswith("Gemini 1k tok today")
    cut = toolbar_line("a very long syntax hint that does not fit", "Gemini 1k tok today", 40)
    assert len(cut) == 39 and cut.endswith("Gemini 1k tok today") and "…" in cut
    assert toolbar_line("hint", "Gemini 1k tok today", 10).endswith("tok today")


def test_the_bar_refreshes_only_when_asked(conn):
    bar = UsageBar(lambda: conn, settings(), now=lambda: NOW)
    assert bar.text == ""
    bar.refresh()
    assert bar.text == "Gemini 0 tok today · Tavily 0/1000 this month"
    add(conn, NOW, model="tavily-basic")
    assert "0/1000" in bar.text, "unchanged until the next refresh"
    assert "1/1000" in bar.refresh()

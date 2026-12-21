"""Phase 11: `vectorscout --usage` — calls, tokens and estimated cost per model template, from usage_log only."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from vectorscout.rendering.model import Note, Table
from vectorscout.rendering.render import to_plain
from vectorscout.report import PRICES, cost, summarize, usage_report
from vectorscout.storage.db import Database
from vectorscout.storage.repos import usage

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


@pytest.fixture
def conn(tmp_path):
    db = Database(tmp_path / "v.db")
    yield db.conn
    db.close()


def log(conn, command, status="ok", model=None, tin=0, tout=0, cached=0, ms=1000, when="2026-12-20T10:00:00.000Z"):
    usage.record(conn, command=command, status=status, latency_ms=ms, model=model, input_tokens=tin,
                 output_tokens=tout, cache_read_tokens=cached)
    conn.execute("UPDATE usage_log SET created_at = ? WHERE id = (SELECT max(id) FROM usage_log)", (when,))


def test_cost_uses_list_prices_and_prices_cached_input_as_input_when_unknown():
    assert cost("gemini-3.6-flash", 1_000_000, 0, 0) == pytest.approx(1.50)
    assert cost("gemini-3.6-flash", 0, 1_000_000, 1_000_000) == pytest.approx(7.50 + 1.50)
    assert cost("claude-sonnet-5-5", 0, 0, 1_000_000) == pytest.approx(0.10)
    assert cost("some-new-model", 10, 10, 0) is None
    assert all(len(p) == 3 for p in PRICES.values())


def test_summary_counts_calls_rejections_and_searches_per_template(conn):
    log(conn, "expand")  # the user's command step: no tokens
    log(conn, "expand:ai", "rejected", "gemini-3.6-flash", 4000, 2000)
    log(conn, "expand:ai", "ok", "gemini-3.6-flash", 4000, 1500, cached=500)
    log(conn, "search_web", "ok", "tavily-basic")
    log(conn, "whatif:ai", "failed", "mystery-model", 100, 0)
    stats = summarize(usage.totals_since(conn, "2026-01-01"))
    expand = stats["expand"]
    assert (expand.calls, expand.rejected, expand.output_tokens, expand.cached) == (1, 1, 3500, 500)
    assert expand.cost == pytest.approx((8000 * 1.5 + 3500 * 7.5 + 500 * 1.5) / 1e6)
    assert stats["search_web"].searches == 1
    assert stats["whatif"].failed == 1 and stats["whatif"].unpriced == {"mystery-model"}


def test_report_orders_by_cost_and_says_what_the_figures_are(conn):
    log(conn, "plan:ai", "ok", "gemini-3.5-flash-lite", 200, 40)
    log(conn, "expand:ai", "ok", "gemini-3.6-flash", 4000, 1500)
    log(conn, "expand:ai", "rejected", "gemini-3.6-flash", 4000, 1500)
    log(conn, "search_web", "ok", "tavily-basic")
    log(conn, "learn:ai", "ok", "gemini-3.6-flash", 9_000_000, 0, when="2026-10-01T00:00:00.000Z")  # too old
    out = usage_report(conn, 7, now=NOW)
    [table] = [b for b in out.blocks if isinstance(b, Table)]
    assert [r[0] for r in table.rows] == ["expand", "plan"]
    assert table.rows[0][1:3] == ["2", "1"], "calls include the one sent back"
    text = to_plain(out)
    assert "1 answer was sent back" in text and "Tavily: 1 web search" in text
    assert "Estimates at list prices" in text and "this installation only" in text and "learn" not in text


def test_an_unknown_model_shows_tokens_without_a_price(conn):
    log(conn, "ask:ai", "ok", "brand-new-model", 1000, 100)
    out = usage_report(conn, 30, now=NOW)
    [table] = [b for b in out.blocks if isinstance(b, Table)]
    assert table.rows[0][-1] == "?" and "models without a known price" in to_plain(out)


def test_an_empty_period_says_so(conn):
    out = usage_report(conn, 1, now=NOW)
    assert [b.text for b in out.blocks if isinstance(b, Note)] == ["No model calls or web searches in this period."]


def test_cli_usage_report_and_a_bad_data_folder(tmp_path, monkeypatch, capsys):
    from vectorscout.cli import main

    monkeypatch.chdir(tmp_path)  # no .env from the project folder
    monkeypatch.setenv("VECTORSCOUT_HOME", str(tmp_path / "home"))
    assert main(["--usage", "--plain"]) == 0
    assert "No model calls" in capsys.readouterr().out
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setenv("VECTORSCOUT_HOME", str(blocker / "home"))  # a folder inside a file cannot exist
    assert main(["--plain", "-c", "help"]) == 2
    err = capsys.readouterr().err
    assert "cannot use its data folder" in err and "Traceback" not in err


def test_a_dated_or_versioned_model_id_uses_its_base_models_price():
    assert cost("claude-sonnet-5-5-20261201", 1_000_000, 0, 0) == pytest.approx(2.00)
    assert cost("gemini-3.5-flash-lite-001", 1_000_000, 0, 0) == pytest.approx(0.30), "the longest base wins"
    assert cost("gemini-3.5-flashy", 1, 1, 0) is None


def test_cli_usage_with_an_unreadable_database_is_one_line(tmp_path, monkeypatch, capsys):
    from vectorscout.cli import main

    monkeypatch.chdir(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    (home / "vectorscout.db").write_bytes(b"this is not a database" * 100)
    monkeypatch.setenv("VECTORSCOUT_HOME", str(home))
    assert main(["--usage", "--plain"]) == 2
    err = capsys.readouterr().err
    assert "cannot read its database" in err and "Traceback" not in err


"""`vectorscout --usage [DAYS]`: tokens, calls and an estimated cost per command (PLAN.md Phase 11).

Built from `usage_log` alone (docs/DATABASE.md §4.5): one row per executed command step, one per model call
(`<template>:ai`, status ok / rejected / failed) and one per Tavily search. Nothing is asked of the providers,
so the figures cover this installation only.

Costs are ESTIMATES at list prices per million tokens, checked on PRICES_CHECKED. Providers change prices and
run promotions (Gemini 3.6 Flash is cheaper until 2027-01-01), so a bill can differ; a model without a known
price shows tokens only. Cached input is priced as ordinary input where no cache price is known (an upper
bound).
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from vectorscout.rendering.model import Note, Output, Table
from vectorscout.storage.repos import usage

PRICES_CHECKED = "2026-12-21"
# model → (input, output, cached input) in US dollars per million tokens; None: not known
PRICES: dict[str, tuple[float, float, float | None]] = {
    "gemini-3.6-flash": (1.50, 7.50, None),  # ai.google.dev pricing (list rate from 2027-01-01)
    "gemini-3.5-flash": (1.50, 7.50, None),  # now served by 3.6 Flash
    "gemini-3.5-flash-lite": (0.30, 2.50, None),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, None),
    "claude-opus-5-5": (4.00, 20.00, 0.20),
}
TAVILY_FREE = 1000  # basic searches (credits) a month on the free plan


def price_of(model: str | None) -> tuple[float, float, float | None] | None:
    """The list price of a model; a dated or versioned ID ("…-20261201", "…-001") uses its base model's."""
    model = model or ""
    if model in PRICES:
        return PRICES[model]
    bases = [m for m in PRICES if model.startswith(m + "-")]
    return PRICES[max(bases, key=len)] if bases else None


def cost(model: str | None, input_tokens: int, output_tokens: int, cached: int) -> float | None:
    price = price_of(model)
    if price is None:
        return None
    rate_in, rate_out, rate_cached = price
    return (input_tokens * rate_in + output_tokens * rate_out + cached * (rate_cached or rate_in)) / 1e6


@dataclass
class CommandUsage:
    command: str
    calls: int = 0  # model calls that returned an answer
    rejected: int = 0  # answers sent back by a check (each was paid for)
    failed: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached: int = 0
    searches: int = 0
    cost: float = 0.0
    unpriced: set[str] = field(default_factory=set)
    call_ms: int = 0


def summarize(rows: list[tuple]) -> dict[str, CommandUsage]:
    """Per model template (and per command for web searches): calls, tokens and estimated cost."""
    out: dict[str, CommandUsage] = defaultdict(lambda: CommandUsage(""))
    for command, status, model, n, tin, tout, cached, ms in rows:
        name = command.removesuffix(":ai")
        u = out[name]
        u.command = name
        tin, tout, cached = tin or 0, tout or 0, cached or 0
        if model == usage.SEARCH_MODEL:
            u.searches += n if status == "ok" else 0
        elif model is not None:  # rows without a model are command steps: no tokens, no cost
            u.calls += n if status == "ok" else 0
            u.rejected += n if status == "rejected" else 0
            u.failed += n if status not in ("ok", "rejected") else 0
            u.input_tokens += tin
            u.output_tokens += tout
            u.cached += cached
            u.call_ms += ms or 0
            price = cost(model, tin, tout, cached)
            if price is None:
                u.unpriced.add(model)
            else:
                u.cost += price
    return dict(out)


def _k(n: int) -> str:
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


def _money(x: float) -> str:
    return f"${x:.4f}" if x < 0.01 else f"${x:.2f}"


def usage_report(conn: sqlite3.Connection, days: int, now: datetime | None = None) -> Output:
    now = now or datetime.now(UTC)
    since = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    stats = summarize(usage.totals_since(conn, since))
    out = Output(command="usage", title=f"Usage, last {days} day{'s' if days != 1 else ''}", sets_context=False)
    paid = sorted((u for u in stats.values() if u.calls or u.rejected or u.failed),
                  key=lambda u: (-u.cost, -(u.input_tokens + u.output_tokens)))
    if not paid and not any(u.searches for u in stats.values()):
        out.blocks.append(Note("No model calls or web searches in this period."))
        return out
    rows = []
    for u in paid:
        attempts = u.calls + u.rejected + u.failed
        tokens = u.input_tokens + u.output_tokens + u.cached
        price = _money(u.cost) + (" + ?" if u.unpriced else "") if u.cost or not u.unpriced else "?"
        rows.append([u.command, str(attempts), str(u.rejected), _k(tokens // max(attempts, 1)),
                     _k(u.output_tokens // max(attempts, 1)), f"{u.call_ms / max(attempts, 1) / 1000:.1f} s", price])
    out.blocks.append(Table(["Model template", "Calls", "Sent back", "Tokens/call", "Output/call", "Time/call",
                             "Est. cost"], rows, title="Model calls"))
    total = sum(u.cost for u in paid)
    rejected = sum(u.rejected for u in paid)
    attempts = sum(u.calls + u.rejected + u.failed for u in paid)
    tokens = sum(u.input_tokens + u.output_tokens + u.cached for u in paid)
    cached = sum(u.cached for u in paid)
    lines = [f"In all: {attempts} model calls, {_k(tokens)} tokens ({_k(cached)} read from the provider's cache), "
             f"about {_money(total)}" + (" plus calls to models without a known price" if any(u.unpriced for u in paid)
                                       else "") + "."]
    if rejected:
        lines.append(f"{rejected} answer{'s were' if rejected != 1 else ' was'} sent back by a check and asked "
                     "again; those calls are included.")
    searches = sum(u.searches for u in stats.values())
    if searches:
        lines.append(f"Tavily: {searches} web search{'es' if searches != 1 else ''} (free plan: {TAVILY_FREE} a "
                     "month).")
    lines.append(f"Estimates at list prices checked on {PRICES_CHECKED}; promotions, free tiers and price changes "
                 "make a bill differ. Counts cover this installation only.")
    out.blocks += [Note(line) for line in lines]
    return out

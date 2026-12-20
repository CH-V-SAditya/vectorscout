"""Concept maps and timelines for `doc`, drawn with matplotlib (PLAN.md §3.11).

matplotlib is imported only when a document is built, so the shell starts without it. A concept map reads
left to right: foundations on the left, each arrow pointing to a concept that builds on it.
"""

from __future__ import annotations

import re
import textwrap
from collections import defaultdict
from pathlib import Path

TEXT_WIDTH_IN = 6.54  # A4 minus the template's margins: a figure this wide fills the line
MAX_PRINT_HEIGHT_IN = 8.0  # the text area is ~9.9 in tall; leave room for the caption (Typst never splits a figure)
MAX_PER_COLUMN = 10  # a longer column (say, 30 unlinked concepts) wraps into several, so the map stays short
MAX_NODES = 40  # a map with more concepts is unreadable on a page; the first 40 (in order) are drawn
_YEAR = re.compile(r"\b(1[5-9]\d\d|20\d\d)\b")


def _pyplot():
    import matplotlib

    matplotlib.use("Agg")  # files only, never a window
    import matplotlib.pyplot as plt

    return plt


def layers(nodes: list[str], links: list[tuple[str, str]]) -> dict[str, int]:
    """Column of each node: 0 for concepts that build on nothing here, else one more than its deepest
    foundation. Cycles (which the graph removes) cannot loop forever: each node is placed at most once."""
    pre: dict[str, list[str]] = defaultdict(list)
    for a, b in links:
        pre[b].append(a)
    level: dict[str, int] = {}

    def place(node: str, visiting: set[str]) -> int:
        if node in level:
            return level[node]
        if node in visiting:
            return 0
        visiting.add(node)
        level[node] = 1 + max((place(p, visiting) for p in pre[node] if p in nodes_set), default=-1)
        return level[node]

    nodes_set = set(nodes)
    for n in nodes:
        place(n, set())
    return level


def page_width(width_in: float, height_in: float) -> int:
    """The share of the text width (percent) that prints the figure at its drawn size, so its labels keep the size
    they were drawn at; smaller when that would print it taller than the page allows."""
    share = max(30, min(100, round(width_in / TEXT_WIDTH_IN * 100)))
    tallest = MAX_PRINT_HEIGHT_IN * width_in / (height_in * TEXT_WIDTH_IN) * 100
    return max(1, min(share, int(tallest)))


def concept_map(nodes: list[tuple[str, str]], links: list[tuple[str, str]], out: Path,
                highlight: str | None = None) -> tuple[float, float]:
    """Draw (id, label) nodes and (foundation, concept) links to a PNG at `out`; returns its size in inches."""
    plt = _pyplot()
    nodes = nodes[:MAX_NODES]
    ids = [n for n, _ in nodes]
    label = dict(nodes)
    links = [(a, b) for a, b in links if a in label and b in label and a != b]
    level = layers(ids, links)
    columns: dict[int, list[str]] = defaultdict(list)
    for n in ids:
        columns[level[n]].append(n)
    # Order each column by the average height of its foundations: fewer crossing arrows.
    y: dict[str, float] = {}
    pre: dict[str, list[str]] = defaultdict(list)
    for a, b in links:
        pre[b].append(a)
    tallest = min(MAX_PER_COLUMN, max(len(c) for c in columns.values()))
    x: dict[str, int] = {}
    drawn = 0  # drawing columns used so far: a level longer than MAX_PER_COLUMN takes several
    for col in sorted(columns):
        members = columns[col]
        if col > 0:
            members.sort(key=lambda n: sum(y[p] for p in pre[n] if p in y) / max(1, len([p for p in pre[n] if p in y]))
                         if any(p in y for p in pre[n]) else tallest)
        for start in range(0, len(members), MAX_PER_COLUMN):
            chunk = members[start:start + MAX_PER_COLUMN]
            gap = tallest / (len(chunk) + 1)
            for i, n in enumerate(chunk, start=1):
                y[n] = tallest - i * gap
                x[n] = drawn
            drawn += 1
    width = min(TEXT_WIDTH_IN * 1.6, 1.9 * drawn + 0.6)
    height = max(1.3, 0.75 * tallest + 0.6)
    fig, ax = plt.subplots(figsize=(width, height))
    ax.set_xlim(-0.6, drawn - 0.4)
    ax.set_ylim(-0.2, tallest + 0.2)
    ax.axis("off")
    for a, b in links:
        ax.annotate("", xy=(x[b] - 0.32, y[b]), xytext=(x[a] + 0.32, y[a]),
                    arrowprops={"arrowstyle": "-|>", "color": "#7a8699", "lw": 0.9, "shrinkA": 2, "shrinkB": 2})
    for n in ids:
        main = n == highlight
        ax.text(x[n], y[n], textwrap.fill(label[n], 18), ha="center", va="center", fontsize=8.5,
                color="white" if main else "#1b2533",
                bbox={"boxstyle": "round,pad=0.35", "fc": "#1f4e8c" if main else "#eef2f8",
                      "ec": "#1f4e8c", "lw": 0.8})
    fig.tight_layout()
    fig.savefig(out, dpi=200)
    plt.close(fig)
    return width, height


def year_of(text: str) -> int | None:
    m = _YEAR.search(text or "")
    return int(m.group(1)) if m else None


def timeline(events: list[tuple[str, str]], out: Path) -> tuple[float, float]:
    """(when, what) events, in the order given, evenly spaced on one line with labels above and below; returns
    the drawing's size in inches."""
    plt = _pyplot()
    count = len(events)
    width = min(TEXT_WIDTH_IN * 1.6, 1.5 * count + 1)
    fig, ax = plt.subplots(figsize=(width, 3.0))
    ax.axhline(0, color="#7a8699", lw=1.2)
    for i, (when, what) in enumerate(events):
        up = 1 if i % 2 == 0 else -1
        ax.plot([i, i], [0, 0.45 * up], color="#7a8699", lw=0.8)
        ax.plot(i, 0, "o", color="#1f4e8c", ms=5)
        ax.text(i, 0.5 * up, f"{when}\n{textwrap.fill(what, 20)}" if up > 0 else f"{textwrap.fill(what, 20)}\n{when}",
                ha="center", va="bottom" if up > 0 else "top", fontsize=8, color="#1b2533")
    ax.set_xlim(-0.8, count - 0.2)
    ax.set_ylim(-1.6, 1.6)
    ax.axis("off")
    fig.tight_layout()
    fig.savefig(out, dpi=200)
    plt.close(fig)
    return width, 3.0

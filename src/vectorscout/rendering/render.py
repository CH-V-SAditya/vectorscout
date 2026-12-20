"""Turn an Output into terminal text.

Two modes:
- rich: colours, panels, trees and tables (interactive terminals);
- plain: simple text with no colour or box drawing (pipes, files, NO_COLOR,
  `--plain`). Plain text is also what tests compare against.

Concept addresses ([1.2]) and citations ([S1]) get distinct styles so they
are never confused. Every output that has sources ends with a Sources footer,
and suggested next steps are shown on one line after it.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable, Iterable

from rich.console import Console, Group, RenderableType
from rich.live import Live
from rich.panel import Panel
from rich.table import Table as RichTable
from rich.text import Text
from rich.tree import Tree

from vectorscout.rendering.citations import check_citations
from vectorscout.rendering.model import (
    Heading,
    Item,
    ItemList,
    Note,
    Output,
    Paragraph,
    Source,
    Steps,
    Table,
)

REVEAL_TOTAL_S = 0.4  # a revealed output takes at most this long, however many lines it has
REVEAL_LINE_S = 0.03
ADDRESS_STYLE = "bold cyan"
CITATION_STYLE = "magenta"
_MARKER_RE = re.compile(r"\[S\d+\]|\[\d+(?:\.\d+)*\]")


def wants_plain(console: Console, force_plain: bool = False) -> bool:
    return force_plain or not console.is_terminal or "NO_COLOR" in os.environ


def styled(text: str, base: str = "") -> Text:
    """Text with citation and address markers highlighted."""
    out = Text(style=base)
    last = 0
    for m in _MARKER_RE.finditer(text):
        out.append(text[last : m.start()])
        marker = m.group(0)
        out.append(marker, style=CITATION_STYLE if marker.startswith("[S") else ADDRESS_STYLE)
        last = m.end()
    out.append(text[last:])
    return out


def _source_line(src: Source) -> str:
    parts = [src.title]
    meta = ", ".join(p for p in (src.publisher, src.date) if p)
    if meta:
        parts.append(f"({meta})")
    parts.append(src.url)
    return " ".join(parts)


# --- plain -----------------------------------------------------------------


def _plain_items(items: list[Item], depth: int, lines: list[str]) -> None:
    indent = "  " * depth
    for item in items:
        head = f"{indent}[{item.address}] {item.label}" if item.address else f"{indent}- {item.label}"
        lines.append(f"{head}: {item.body}" if item.body else head)
        for key, value in item.fields:
            lines.append(f"{indent}    {key}: {value}")
        _plain_items(item.children, depth + 1, lines)


def to_plain(output: Output) -> str:
    lines: list[str] = []
    if output.title:
        lines += [output.title, "=" * len(output.title), ""]
    for block in output.blocks:
        match block:
            case Heading(text=text, level=level):
                lines += [text, ("-" if level > 1 else "=") * len(text)]
            case Paragraph(text=text):
                lines.append(text)
            case Note(text=text, tone=tone):
                lines.append(f"{'Warning' if tone == 'warning' else 'Note'}: {text}")
            case ItemList(items=items, title=title):
                if title:
                    lines.append(title)
                _plain_items(items, 0, lines)
            case Steps(steps=steps, title=title):
                if title:
                    lines.append(title)
                lines += [f"[STEP {i}] {s}" for i, s in enumerate(steps, start=1)]
            case Table(columns=columns, rows=rows, title=title):
                if title:
                    lines.append(title)
                widths = [
                    max(len(str(c)), *(len(str(r[i])) for r in rows)) if rows else len(str(c))
                    for i, c in enumerate(columns)
                ]
                if any(columns):
                    header = "  ".join(str(c).ljust(w) for c, w in zip(columns, widths, strict=True))
                    lines.append(header.rstrip())
                for row in rows:
                    lines.append("  ".join(str(c).ljust(w) for c, w in zip(row, widths, strict=True)).rstrip())
        lines.append("")
    if output.sources:
        lines.append("Sources")
        lines += [f"[{src.id}] {_source_line(src)}" for src in output.sources]
        lines.append("")
    if output.suggestions:
        lines.append("Next: " + "  ·  ".join(output.suggestions))
    return "\n".join(lines).rstrip() + "\n"


# --- rich ------------------------------------------------------------------


def _rich_label(item: Item) -> Text:
    label = Text()
    if item.address:
        label.append(f"[{item.address}] ", style=ADDRESS_STYLE)
    label.append_text(styled(item.label, "bold"))
    if item.body:
        label.append(" — ")
        label.append_text(styled(item.body))
    return label


def _rich_tree(items: list[Item], title: str | None) -> Tree:
    tree = Tree(Text(title or "", style="bold"), hide_root=title is None, guide_style="dim")

    def add(node: Tree, children: list[Item]) -> None:
        for item in children:
            branch = node.add(_rich_label(item))
            for key, value in item.fields:
                branch.add(Text.assemble((f"{key}: ", "dim"), styled(value)))
            add(branch, item.children)

    add(tree, items)
    return tree


def _rich_cards(items: list[Item]) -> Group:
    panels = []
    for item in items:
        body = Text()
        if item.body:
            body.append_text(styled(item.body))
        for key, value in item.fields:
            if body:
                body.append("\n")
            body.append(f"{key}: ", style="bold dim")
            body.append_text(styled(value))
        title = Text.assemble((f"[{item.address}] ", ADDRESS_STYLE), (item.label, "bold"))
        panels.append(Panel(body, title=title, title_align="left", border_style="dim"))
    return Group(*panels)


def to_renderables(output: Output) -> list[RenderableType]:
    parts: list[RenderableType] = []
    if output.title:
        parts.append(Text(output.title, style="bold underline"))
    for block in output.blocks:
        match block:
            case Heading(text=text, level=level):
                parts.append(Text(text, style="bold" if level > 1 else "bold underline"))
            case Paragraph(text=text):
                parts.append(styled(text))
            case Note(text=text, tone=tone):
                parts.append(styled(text, "yellow" if tone == "warning" else "dim italic"))
            case ItemList(items=items, title=title, style=style):
                parts.append(_rich_cards(items) if style == "cards" else _rich_tree(items, title))
            case Steps(steps=steps, title=title):
                if title:
                    parts.append(Text(title, style="bold"))
                for i, step in enumerate(steps, start=1):
                    parts.append(Text.assemble((f"[STEP {i}] ", ADDRESS_STYLE), styled(step)))
            case Table(columns=columns, rows=rows, title=title):
                table = RichTable(title=title, title_justify="left", header_style="bold", expand=False,
                                  show_header=any(columns))
                for col in columns:
                    table.add_column(col)
                for row in rows:
                    table.add_row(*(styled(str(cell)) for cell in row))
                parts.append(table)
    if output.sources:
        footer = Text("Sources", style="bold")
        for src in output.sources:
            footer.append("\n")
            footer.append(f"[{src.id}] ", style=CITATION_STYLE)
            footer.append(_source_line(src))
        parts.append(footer)
    if output.suggestions:
        line = Text("Next: ", style="dim")
        for i, suggestion in enumerate(output.suggestions):
            if i:
                line.append("  ·  ", style="dim")
            line.append(suggestion, style="green")
        parts.append(line)
    return parts


class Renderer:
    def __init__(self, console: Console, plain: bool = False, sleep: Callable[[float], None] = time.sleep) -> None:
        self.console = console
        self.plain = wants_plain(console, plain)
        self.sleep = sleep

    def render(self, output: Output) -> None:
        """Print an output. Raises CitationError if it breaks the citation contract."""
        check_citations(output)
        if self.plain:
            self.console.print(to_plain(output), end="", markup=False, highlight=False, soft_wrap=True)
            return
        if output.animate and self.console.is_terminal:
            self._reveal(to_renderables(output))
            return
        for part in to_renderables(output):
            self.console.print(part)
            self.console.print()

    def _reveal(self, parts: list[RenderableType]) -> None:
        """Print line by line with a short pause (the `foundation` map draws itself); the first line at once."""
        lines = []
        for part in parts:
            lines += self.console.render_lines(part, self.console.options, pad=False)
            lines.append([])
        pause = min(REVEAL_LINE_S, REVEAL_TOTAL_S / max(len(lines), 1))
        for i, line in enumerate(lines):
            if i:
                self.sleep(pause)
            text = Text(no_wrap=True)
            for segment in line:
                if not segment.control:
                    text.append(segment.text, segment.style)
            self.console.print(text)

    def message(self, text: str, tone: str = "info") -> None:
        if self.plain:
            prefix = {"error": "Error: ", "warning": "Warning: "}.get(tone, "")
            self.console.print(prefix + text, markup=False, highlight=False, soft_wrap=True)
            return
        style = {"error": "bold red", "warning": "yellow", "success": "green", "dim": "dim"}.get(tone, "")
        self.console.print(styled(text, style))

    def stream(self, chunks: Iterable[str]) -> str:
        """Show text as it arrives (long AI replies). Returns the full text."""
        received: list[str] = []
        if self.plain:
            for chunk in chunks:
                received.append(chunk)
                self.console.print(chunk, end="", markup=False, highlight=False, soft_wrap=True)
            self.console.print()
            return "".join(received)
        with Live(Text(), console=self.console, refresh_per_second=12, transient=False) as live:
            for chunk in chunks:
                received.append(chunk)
                live.update(styled("".join(received)))
        return "".join(received)

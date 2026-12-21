"""The document `doc` builds before it becomes a PDF (PLAN.md §3.11, docs/API_FLOW.md §6.7).

A Document is sections of parts; a part is one command output (the same Output the terminal showed) or one
of the user's notes. `to_data` turns it into the JSON the Typst template reads: every source becomes one
bibliography entry, numbered across the whole document, and every [S#] marker points to it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

from vectorscout.rendering.model import Heading, Item, ItemList, Note, Output, Paragraph, Source, Steps, Table

Format = Literal["outputs", "study_notes", "journal"]
FORMAT_NAMES = {"outputs": "Outputs", "study_notes": "Study notes", "journal": "Learning journal"}

# The template's layout for each command's output ("template per output type"); anything else is "default".
LAYOUTS = {
    "teach": "lesson", "continue": "lesson", "skip": "lesson",
    "foundation": "map", "core": "map", "jargon": "map",
    "scan": "cards", "focus": "cards",
}

_CITE = re.compile(r"\[S(\d+)\]")
# What a lesson says to the person at the keyboard (its progress bar, "Type continue…"): left out on paper.
_LESSON_PROGRESS = re.compile(r"^[■□]+\s+\d+/\d+$")
_LESSON_PROMPTS = ("Next: lesson", "That was the last lesson", "Resuming your course", "Skipped lessons can be read")


def _on_paper(block, layout: str) -> bool:
    if layout != "lesson":
        return True
    if isinstance(block, Paragraph) and _LESSON_PROGRESS.match(block.text.strip()):
        return False
    return not (isinstance(block, Note) and block.text.startswith(_LESSON_PROMPTS))


@dataclass
class Figure:
    file: str  # the asset's name inside the build folder
    caption: str
    kind: Literal["diagram", "image"] = "diagram"
    source_url: str | None = None  # a fetched image: the source it came with (cited in the caption)
    width: int = 85  # percent of the text width
    place: Literal["top", "bottom"] = "top"


@dataclass
class Part:
    output: Output
    heading: str | None = None
    meta: str | None = None  # journal: "#4 · 10:32 · teach transformer"
    figures: list[Figure] = field(default_factory=list)


@dataclass
class NotePart:
    text: str
    meta: str | None = None


@dataclass
class Section:
    title: str
    parts: list[Part | NotePart] = field(default_factory=list)
    label: str | None = None  # the path(s), when a session spans several
    figures: list[Figure] = field(default_factory=list)


@dataclass
class Document:
    title: str
    format: Format
    subtitle: str = ""
    sections: list[Section] = field(default_factory=list)
    contents: bool = False  # a contents page (session and path documents)
    map: Figure | None = None  # the concept map of everything covered
    breaks: bool = False  # each section starts on a new page

    def parts(self) -> list[Part]:
        return [p for s in self.sections for p in s.parts if isinstance(p, Part)]


class Bibliography:
    """Sources numbered by first citation across the document, one entry per URL."""

    def __init__(self) -> None:
        self.entries: list[Source] = []
        self._by_url: dict[str, int] = {}

    def number(self, source: Source) -> int:
        if source.url not in self._by_url:
            self.entries.append(source)
            self._by_url[source.url] = len(self.entries)
        return self._by_url[source.url]

    def number_of(self, url: str) -> int | None:
        return self._by_url.get(url)


def _runs(text: str, sources: dict[str, Source], bib: Bibliography) -> list[dict[str, Any]]:
    """Plain text and citations. A marker naming no source of its output is dropped, never shown."""
    out: list[dict[str, Any]] = []
    pos = 0
    for m in _CITE.finditer(text):
        if m.start() > pos:
            out.append({"t": text[pos:m.start()]})
        src = sources.get(f"S{m.group(1)}")
        if src is not None:
            out.append({"c": bib.number(src)})
        pos = m.end()
    if pos < len(text):
        out.append({"t": text[pos:]})
    return _tidy(out)


def _tidy(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop the space left before a dropped marker's punctuation, and empty pieces."""
    return [r for r in runs if "c" in r or r["t"]]


def _item(item: Item, sources: dict[str, Source], bib: Bibliography) -> dict[str, Any]:
    return {
        "address": item.address,
        "label": _runs(item.label, sources, bib),
        "body": _runs(item.body, sources, bib),
        "fields": [{"name": k, "value": _runs(v, sources, bib)} for k, v in item.fields],
        "children": [_item(c, sources, bib) for c in item.children],
    }


def _block(block, sources: dict[str, Source], bib: Bibliography) -> dict[str, Any]:
    match block:
        case Heading(text=text, level=level):
            return {"type": "heading", "level": level, "runs": _runs(text, sources, bib)}
        case Paragraph(text=text):
            return {"type": "paragraph", "runs": _runs(text, sources, bib)}
        case Note(text=text, tone=tone):
            return {"type": "note", "tone": tone, "runs": _runs(text, sources, bib)}
        case ItemList(items=items, title=title, style=style):
            return {"type": "items", "title": title, "style": style,
                    "items": [_item(i, sources, bib) for i in items]}
        case Steps(steps=steps, title=title):
            return {"type": "steps", "title": title, "steps": [_runs(s, sources, bib) for s in steps]}
        case Table(columns=columns, rows=rows, title=title):
            width = len(columns)
            fixed = [(row + [""] * width)[:width] for row in rows]
            return {"type": "table", "title": title, "columns": list(columns),
                    "rows": [[_runs(c, sources, bib) for c in row] for row in fixed]}
    raise TypeError(f"unknown block {type(block).__name__}")


def _figure(fig: Figure, bib: Bibliography) -> dict[str, Any]:
    caption: list[dict[str, Any]] = [{"t": fig.caption}]
    link = None
    if fig.source_url:
        n = bib.number_of(fig.source_url)
        if n is not None:
            caption.append({"t": " "})
            caption.append({"c": n})
        link = fig.source_url
    return {"file": fig.file, "caption": caption, "link": link, "width": fig.width, "place": fig.place}


def _detail(src: Source) -> str:
    return ", ".join(x for x in (src.shown_publisher, (src.date or "")[:10]) if x)


def to_data(doc: Document) -> dict[str, Any]:
    """The JSON the template reads. Citations are numbered in reading order."""
    bib = Bibliography()
    sections = []
    for section in doc.sections:
        parts = []
        for part in section.parts:
            if isinstance(part, NotePart):
                parts.append({"type": "note", "text": part.text, "meta": part.meta})
                continue
            out = part.output
            layout = LAYOUTS.get(out.command, "default")
            sources = {s.id: s for s in out.sources}
            blocks = [_block(b, sources, bib) for b in out.blocks if _on_paper(b, layout)]
            parts.append({"type": "output", "layout": layout,
                          "heading": part.heading, "meta": part.meta, "blocks": blocks,
                          "figures": [_figure(f, bib) for f in part.figures]})
        sections.append({"title": section.title, "label": section.label, "parts": parts,
                         "figures": [_figure(f, bib) for f in section.figures]})
    return {
        "title": doc.title,
        "subtitle": doc.subtitle,
        "contents": doc.contents,
        "breaks": doc.breaks,
        "map": _figure(doc.map, bib) if doc.map else None,
        "sections": sections,
        "bibliography": [{"n": i, "title": s.title, "detail": _detail(s), "url": s.url}
                         for i, s in enumerate(bib.entries, start=1)],
    }


def cited_urls(output: Output) -> list[str]:
    """The URLs an output cites, in order of first citation."""
    by_id = {s.id: s.url for s in output.sources}
    seen: dict[str, None] = {}
    for text in output.texts():
        for m in _CITE.finditer(text):
            url = by_id.get(f"S{m.group(1)}")
            if url:
                seen.setdefault(url, None)
    return list(seen)

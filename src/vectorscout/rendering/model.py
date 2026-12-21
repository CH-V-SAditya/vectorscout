"""What a command produces: an Output made of blocks, sources and suggestions.

Commands never print directly. They return an Output; the renderer turns it
into terminal text (rich or plain), and later `doc` turns the same Output into
a PDF. Important concepts live in ItemLists and are numbered [1], [1.1]...
when the output is finalized, so later commands can refer to them.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Literal

from vectorscout.syntax import Address


class InvalidReference(LookupError):
    """A reference such as [4.2] does not exist in the output it points to."""


@dataclass
class Source:
    id: str  # "S1", "S2"...
    title: str
    url: str
    publisher: str | None = None
    date: str | None = None
    kind: str = "web"  # paper, blog_post, concept, video...

    @property
    def shown_publisher(self) -> str | None:
        """The publisher, unless the title already ends with it ("Attention (Wikipedia)")."""
        if self.publisher and self.title.endswith(f"({self.publisher})"):
            return None
        return self.publisher


@dataclass
class Heading:
    text: str
    level: int = 1


@dataclass
class Paragraph:
    text: str


@dataclass
class Note:
    text: str
    tone: Literal["hint", "warning"] = "hint"


@dataclass
class Item:
    """A numbered, addressable concept or entry."""

    label: str
    body: str = ""
    fields: list[tuple[str, str]] = field(default_factory=list)
    children: list[Item] = field(default_factory=list)
    concept: str | None = None  # canonical subject when it differs from the label
    concept_id: str | None = None  # the concept's ID (QID) when the item is a known concept: drill-down uses it
    address: str = ""  # filled in by Output.finalize()

    @property
    def subject(self) -> str:
        return self.concept or self.label


@dataclass
class ItemList:
    items: list[Item]
    title: str | None = None
    style: Literal["tree", "list", "cards", "timeline"] = "list"


@dataclass
class Steps:
    steps: list[str]
    title: str | None = None


@dataclass
class Table:
    columns: list[str]
    rows: list[list[str]]
    title: str | None = None


Block = Heading | Paragraph | Note | ItemList | Steps | Table


@dataclass
class Output:
    command: str
    title: str | None = None
    subject: str | None = None  # main subject, used by `> cmd` without a reference
    blocks: list[Block] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)
    # False for confirmations and previews: they are shown but do not become the
    # target of references ([1.2]) or the input of the next `>` step.
    sets_context: bool = True
    animate: bool = False  # reveal the output line by line in an interactive terminal (`foundation`)
    _index: dict[tuple[int, ...], Item] = field(default_factory=dict, repr=False)

    # -- numbering ----------------------------------------------------------

    def finalize(self) -> Output:
        """Number every item: top level continues across lists, children nest."""
        self._index = {}
        counter = 0

        def number(items: list[Item], prefix: tuple[int, ...]) -> None:
            for i, item in enumerate(items, start=1):
                path = (*prefix, i)
                item.address = ".".join(map(str, path))
                self._index[path] = item
                number(item.children, path)

        for block in self.blocks:
            if isinstance(block, ItemList):
                for item in block.items:
                    counter += 1
                    item.address = str(counter)
                    self._index[(counter,)] = item
                    number(item.children, (counter,))
        return self

    def items(self) -> Iterator[Item]:
        return iter(self._index.values())

    @property
    def addresses(self) -> list[str]:
        return [f"[{item.address}]" for item in self._index.values()]

    def resolve(self, address: Address) -> list[Item]:
        """Return the items an address points to, or raise InvalidReference."""
        if not self._index:
            raise InvalidReference(address.text)
        if address.all:
            return [self._index[k] for k in sorted(self._index) if len(k) == 1]
        if address.end is None:
            item = self._index.get(address.start)
            if item is None:
                raise InvalidReference(address.text)
            return [item]
        parent, first, last = address.start[:-1], address.start[-1], address.end[-1]
        found = [self._index.get((*parent, i)) for i in range(first, last + 1)]
        if any(item is None for item in found):
            raise InvalidReference(address.text)
        return [item for item in found if item is not None]

    # -- text access (citations, plain rendering, docs) ---------------------

    def texts(self) -> Iterator[str]:
        """Every piece of text in the output that may carry citation markers."""

        def walk(items: list[Item]) -> Iterator[str]:
            for item in items:
                yield item.label
                yield item.body
                for _, value in item.fields:
                    yield value
                yield from walk(item.children)

        for block in self.blocks:
            match block:
                case Heading(text=t) | Paragraph(text=t) | Note(text=t):
                    yield t
                case ItemList(items=items):
                    yield from walk(items)
                case Steps(steps=steps):
                    yield from steps
                case Table(rows=rows):
                    for row in rows:
                        yield from row


# -- serialization (session storage, docs/DATABASE.md §4.4) -------------------

_BLOCK_TYPES: dict[str, type] = {
    "heading": Heading, "paragraph": Paragraph, "note": Note,
    "items": ItemList, "steps": Steps, "table": Table,
}
_BLOCK_NAMES = {cls: name for name, cls in _BLOCK_TYPES.items()}


def _item_to_dict(item: Item) -> dict[str, Any]:
    data: dict[str, Any] = {"label": item.label}
    if item.body:
        data["body"] = item.body
    if item.fields:
        data["fields"] = [list(pair) for pair in item.fields]
    if item.children:
        data["children"] = [_item_to_dict(child) for child in item.children]
    if item.concept:
        data["concept"] = item.concept
    if item.concept_id:
        data["concept_id"] = item.concept_id
    return data


def _item_from_dict(data: dict[str, Any]) -> Item:
    return Item(
        label=data["label"],
        body=data.get("body", ""),
        fields=[(k, v) for k, v in data.get("fields", [])],
        children=[_item_from_dict(child) for child in data.get("children", [])],
        concept=data.get("concept"),
        concept_id=data.get("concept_id"),
    )


def output_to_dict(output: Output) -> dict[str, Any]:
    blocks = []
    for block in output.blocks:
        kind = _BLOCK_NAMES[type(block)]
        if isinstance(block, ItemList):
            body: dict[str, Any] = {"items": [_item_to_dict(i) for i in block.items],
                                    "title": block.title, "style": block.style}
        else:
            body = dict(block.__dict__)
        blocks.append({"type": kind, **body})
    return {
        "version": 1,
        "command": output.command,
        "title": output.title,
        "subject": output.subject,
        "blocks": blocks,
        "sources": [dict(src.__dict__) for src in output.sources],
        "suggestions": list(output.suggestions),
    }


def output_from_dict(data: dict[str, Any]) -> Output:
    """Rebuild an Output saved by output_to_dict, numbered and ready for references."""
    blocks: list[Block] = []
    for raw in data.get("blocks", []):
        raw = dict(raw)
        cls = _BLOCK_TYPES[raw.pop("type")]
        if cls is ItemList:
            raw["items"] = [_item_from_dict(i) for i in raw["items"]]
        blocks.append(cls(**raw))
    return Output(
        command=data["command"],
        title=data.get("title"),
        subject=data.get("subject"),
        blocks=blocks,
        sources=[Source(**src) for src in data.get("sources", [])],
        suggestions=list(data.get("suggestions", [])),
    ).finalize()


_CITE_RE = re.compile(r"\[S(\d+)\]")


def _rewrite_citations(output: Output, mapping: dict[str, str]) -> None:
    """Replace citation markers in place, e.g. {"S1": "S4"}."""

    def fix(text: str) -> str:
        return _CITE_RE.sub(lambda m: f"[{mapping.get('S' + m.group(1), 'S' + m.group(1))}]", text)

    def fix_items(items: list[Item]) -> None:
        for item in items:
            item.label, item.body = fix(item.label), fix(item.body)
            item.fields = [(k, fix(v)) for k, v in item.fields]
            fix_items(item.children)

    for block in output.blocks:
        match block:
            case Heading() | Paragraph() | Note():
                block.text = fix(block.text)
            case ItemList(items=items):
                fix_items(items)
            case Steps():
                block.steps = [fix(s) for s in block.steps]
            case Table():
                block.rows = [[fix(c) for c in row] for row in block.rows]


def combine(command: str, outputs: list[Output], title: str | None = None) -> Output:
    """Merge the outputs of a fan-out ([*], [1-3]) into one output.

    Sources are deduplicated by URL and renumbered, and every citation marker
    is rewritten to match, so [S1] in two outputs never collides.
    """
    merged = Output(command=command, title=title, subject=outputs[0].subject if outputs else None)
    by_url: dict[str, Source] = {}
    for out in outputs:
        mapping: dict[str, str] = {}
        for src in out.sources:
            if src.url not in by_url:
                new_id = f"S{len(by_url) + 1}"
                by_url[src.url] = Source(**{**src.__dict__, "id": new_id})
            mapping[src.id] = by_url[src.url].id
        _rewrite_citations(out, mapping)
        if out.title:
            merged.blocks.append(Heading(out.title, level=2))
        merged.blocks.extend(out.blocks)
    merged.sources = list(by_url.values())
    if outputs:
        merged.suggestions = outputs[-1].suggestions
    return merged.finalize()

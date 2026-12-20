"""`doc`: collect outputs → document → PDF (Phase 9; PLAN.md §3.11, docs/API_FLOW.md §6.7). No AI calls.

1. Scope: this line's outputs, the last output, entries #a-#b, pinned entries, a whole session, or every
   session of the active path. Only steps that succeeded count; `doc`'s own confirmations never do.
2. Format: `outputs` (one section per output), `study_notes` (grouped by concept, foundations first,
   duplicates merged, notes next to their concept) or `journal` (by day, with the commands typed).
3. Diagrams: a concept map per `foundation` / `core` / `jargon` / `teach` output, or one map of everything a
   session covered; a timeline for dated lists.
4. Images published with the cited sources (fetched through the fetch layer, cached, at most six).
5. One bibliography for the whole document; Typst builds the PDF into the documents folder.
"""

from __future__ import annotations

import datetime as dt
import re
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

from vectorscout.documents.model import (
    FORMAT_NAMES,
    Document,
    Figure,
    Format,
    NotePart,
    Part,
    Section,
    cited_urls,
    to_data,
)
from vectorscout.knowledge.graph.order import Edge, order_set, reduce
from vectorscout.rendering.model import ItemList, Output, output_from_dict

if TYPE_CHECKING:
    from vectorscout.fetch.pipeline import FetchPipeline
    from vectorscout.knowledge.api import KnowledgeAPI
    from vectorscout.workflows.workspace import TimelineEntry, Workspace

SKIPPED_COMMANDS = frozenset({"doc", "help", "stop"})  # confirmations and pauses are not content
MAP_COMMANDS = frozenset({"foundation", "core", "jargon", "teach"})
DATE_FIELDS = ("date", "year", "period", "when", "published")
MAX_IMAGES = 6
IMAGE_SECONDS = 6.0  # all image fetching for one document; what is not reached in time is skipped
OTHER = "Other outputs"
NOTES = "Your notes"


class DocError(Exception):
    """The document cannot be made; the message says why and what to do."""


@dataclass
class Scope:
    kind: Literal["line", "last", "entries", "pinned", "session", "path"]
    format: Format = "outputs"
    session_name: str | None = None
    start: int | None = None
    end: int | None = None

    def describe(self, session: str | None, path: str | None) -> str:
        match self.kind:
            case "line" | "last":
                return "this line" if self.kind == "line" else "the last output"
            case "entries":
                return f"entries #{self.start}–#{self.end}" if self.end != self.start else f"entry #{self.start}"
            case "pinned":
                return "pinned entries"
            case "session":
                return f"session {session}"
        return f"path {path}"


@dataclass
class Piece:
    output: Output
    seq: int | None = None
    when: str | None = None  # stored UTC time
    typed: str | None = None  # the line as typed (first step of an entry only)
    path: str | None = None
    session: str | None = None  # entry numbers restart in each session: `doc path` labels them with it


@dataclass
class NotePiece:
    text: str
    seq: int | None = None
    when: str | None = None
    path: str | None = None
    session: str | None = None


@dataclass
class DocResult:
    file: Path
    title: str
    format: Format
    pages: int
    sections: int
    sources: int
    diagrams: int
    images: int
    skipped_images: list[str] = field(default_factory=list)
    left_out: str | None = None  # why ordering, concept links and images are missing (the store failed to open)


def _local(stamp: str | None) -> dt.datetime | None:
    if not stamp:
        return None
    try:
        return dt.datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return None


def _heading(out: Output) -> str:
    return out.title or " ".join(x for x in (out.command, out.subject) if x)


def _direct(pairs) -> list[tuple[str, str]]:
    """(foundation, concept) pairs without the ones another route already shows."""
    return [(e.pre, e.post) for e in reduce(Edge(a, b, 1.0) for a, b in sorted(set(pairs)))]


def _norm(text: str) -> str:
    return " ".join(text.lower().split())


def _ref(piece: Piece | NotePiece, sessions: bool) -> str | None:
    """`#4`, or `2026-12-19 #4` when the document spans several sessions (each numbers its entries from 1)."""
    if not piece.seq:
        return None
    return f"{piece.session} #{piece.seq}" if sessions and piece.session else f"#{piece.seq}"


class DocWorkflow:
    def __init__(self, workspace: Workspace | None, knowledge: KnowledgeAPI | None, fetch: FetchPipeline | None,
                 folder: Path, notify: Callable[[str], None] | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 connect: Callable[[], tuple[KnowledgeAPI | None, FetchPipeline | None]] | None = None) -> None:
        """`connect` opens the knowledge store and fetch pipeline on first use instead (the shell's stack); if
        that fails the document is still made, without foundations-first order, links between concepts or images."""
        self.workspace = workspace
        self._knowledge = knowledge
        self._fetch = fetch
        self._connect = connect
        self.left_out: str | None = None
        self.folder = folder
        self.notify = notify
        self.clock = clock
        self._resolved: dict[str, tuple[str, str] | None] = {}
        self._diagrams: dict[str, tuple] = {}  # asset name → what to draw

    def _open(self) -> None:
        if self._connect is None:
            return
        connect, self._connect = self._connect, None
        try:
            self._knowledge, self._fetch = connect()
        except Exception as exc:  # any failure to build the stack: the document is still worth making
            self.left_out = f"the knowledge store could not be opened ({exc.__class__.__name__}: {exc})"

    @property
    def knowledge(self) -> KnowledgeAPI | None:
        self._open()
        return self._knowledge

    @property
    def fetch(self) -> FetchPipeline | None:
        self._open()
        return self._fetch

    # -- 1. scope ----------------------------------------------------------------------------------

    def collect(self, scope: Scope, *, line_outputs: list[Output], last_output: Output | None,
                path_id: int | None) -> tuple[list[Piece | NotePiece], int | None, str | None]:
        """The pieces in reading order, the session they came from (if one) and its name."""
        if scope.kind == "line":
            pieces = [Piece(o) for o in line_outputs if o.command not in SKIPPED_COMMANDS]
            if not pieces:
                raise DocError("Nothing on this line to put in a document.")
            return pieces, None, None
        if scope.kind == "last":
            if last_output is None or last_output.command in SKIPPED_COMMANDS:
                raise DocError('Nothing to put in a document yet: run a command first, or name entries: '
                               'doc #2-#5 "<title>"')
            return [Piece(last_output)], None, None
        ws = self._workspace()
        if scope.kind == "path":
            if path_id is None:
                raise DocError('No active path. Switch to one first (switch <path>), or use: doc session "<title>"')
            pieces: list[Piece | NotePiece] = []
            for session in ws.path_sessions(path_id):
                pieces += self._pieces([e for e in ws.timeline(session.id) if e.entry.path_id == path_id],
                                       session.name)
            if not any(isinstance(p, Piece) for p in pieces):
                raise DocError("This path's sessions have no outputs to put in a document yet.")
            return pieces, None, None
        session = ws.session_named(scope.session_name) if scope.session_name else ws.current_session()
        timeline = ws.timeline(session.id)
        if scope.kind == "entries":
            top = max((e.entry.seq for e in timeline), default=0)
            assert scope.start is not None and scope.end is not None
            if scope.end > top:
                raise DocError(f"This session has entries #1–#{top}." if top else "This session is empty.")
            timeline = [e for e in timeline if scope.start <= e.entry.seq <= scope.end]
        elif scope.kind == "pinned":
            pinned = [e for e in timeline if e.entry.pinned and e.entry.kind != "note"]
            if not pinned:
                raise DocError("Nothing is pinned in this session. Pin entries first: pin #3")
            timeline = [e for e in timeline if e.entry.pinned or e.entry.kind == "note"]
        pieces = self._pieces(timeline, session.name)
        if not any(isinstance(p, Piece) for p in pieces):
            what = "These entries have" if scope.kind == "entries" else "This session has"
            raise DocError(f"{what} no outputs to put in a document (failed commands are left out).")
        return pieces, session.id, session.name

    def _workspace(self) -> Workspace:
        if self.workspace is None:
            raise DocError("Session documents need the database, which is unavailable in this run.")
        return self.workspace

    @staticmethod
    def _pieces(timeline: list[TimelineEntry], session: str | None = None) -> list[Piece | NotePiece]:
        out: list[Piece | NotePiece] = []
        for t in timeline:
            e = t.entry
            if e.kind == "note":
                out.append(NotePiece(e.typed_text, e.seq, e.created_at, e.path_name, session))
                continue
            if e.status not in ("ok", "partial"):
                continue  # failed and cancelled lines are left out
            first = True
            for step in t.steps:
                if step.status != "ok" or not step.output or step.command in SKIPPED_COMMANDS:
                    continue
                out.append(Piece(output_from_dict(step.output), e.seq, e.created_at,
                                 e.typed_text if first else None, e.path_name, session))
                first = False
        return out

    # -- 2. layout ---------------------------------------------------------------------------------

    def _concept(self, subject: str | None) -> tuple[str, str] | None:
        """(concept ID, label) for an output's subject, when it is a known concept."""
        if not subject or self.knowledge is None:
            return None
        key = _norm(subject)
        if key not in self._resolved:
            found = self.knowledge.resolve_concept(subject, fuzzy=False)
            self._resolved[key] = (found.concept.id, found.concept.label) if found.concept else None
        return self._resolved[key]

    def _foundations_among(self, ids: list[str]) -> list[tuple[str, str]]:
        if self.knowledge is None or len(ids) < 2:
            return []
        return self.knowledge.graph.foundations_among(ids)

    def outputs_document(self, title: str, pieces: list[Piece | NotePiece], entries: bool) -> Document:
        doc = Document(title=title, format="outputs")
        for p in pieces:
            if isinstance(p, NotePiece):
                note = NotePart(p.text, _ref(p, False))
                if doc.sections:
                    doc.sections[-1].parts.append(note)
                else:
                    doc.sections.append(Section(NOTES, [note]))
                continue
            meta = f"{_ref(p, False)} · {p.typed}" if entries and p.seq and p.typed else None
            doc.sections.append(Section(_heading(p.output), [Part(p.output, meta=meta)]))
        return doc

    def study_notes(self, title: str, pieces: list[Piece | NotePiece]) -> Document:
        """Grouped by concept, foundations first; the latest of two identical outputs kept; notes placed with
        the concept they name, else with the output they followed."""
        groups: dict[str, list[Piece | NotePiece]] = {}
        names: dict[str, str] = {}
        concept_ids: dict[str, str] = {}
        latest: dict[tuple[str, str, str], Piece] = {}
        last_key: str | None = None
        notes: list[tuple[NotePiece, str | None]] = []
        for p in pieces:
            if isinstance(p, NotePiece):
                notes.append((p, last_key))
                continue
            found = self._concept(p.output.subject)
            if found:
                key, names[f"c:{found[0]}"] = f"c:{found[0]}", found[1]
                concept_ids[key] = found[0]
            elif p.output.subject:
                key = f"s:{_norm(p.output.subject)}"
                names.setdefault(key, p.output.subject)
            else:
                key, names["other"] = "other", OTHER
            groups.setdefault(key, [])
            latest[(key, p.output.command, _heading(p.output))] = p
            last_key = key
        for (key, _, _), p in latest.items():
            groups[key].append(p)
        for note, after in notes:
            key = self._note_home(note.text, names) or after
            if key is None:
                key, names[NOTES] = NOTES, NOTES
                groups.setdefault(key, [])
            groups[key].append(note)

        first_seen = list(groups)
        pairs = [(f"c:{a}", f"c:{b}") for a, b in self._foundations_among(list(concept_ids.values()))]
        order = order_set([k for k in first_seen if k not in ("other", NOTES)], pairs)
        order += [k for k in ("other", NOTES) if k in groups]
        paths = {p.path for p in pieces if p.path}
        sessions = len({p.session for p in pieces if p.session}) > 1
        position = {id(p): i for i, p in enumerate(pieces)}  # reading order (entry numbers restart per session)
        doc = Document(title=title, format="study_notes", contents=True, breaks=True)
        for key in order:
            members = sorted(groups[key], key=lambda p: position[id(p)])
            label = ", ".join(sorted({p.path for p in members if p.path})) if len(paths) > 1 else None
            section = Section(names[key], label=label or None)
            for p in members:
                if isinstance(p, NotePiece):
                    section.parts.append(NotePart(p.text, _ref(p, sessions)))
                else:
                    heading = _heading(p.output)
                    section.parts.append(Part(p.output, heading=None if heading == names[key] else heading))
            doc.sections.append(section)
        self._session_map(doc, [(concept_ids[k], names[k]) for k in order if k in concept_ids], pieces)
        return doc

    @staticmethod
    def _note_home(text: str, names: dict[str, str]) -> str | None:
        """The group whose concept the note names (the longest name wins)."""
        best: tuple[int, str] | None = None
        for key, name in names.items():
            if key in ("other", NOTES) or len(name) < 2:
                continue
            named = re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.IGNORECASE)
            if named and (best is None or len(name) > best[0]):
                best = (len(name), key)
        return best[1] if best else None

    def journal(self, title: str, pieces: list[Piece | NotePiece]) -> Document:
        doc = Document(title=title, format="journal", contents=True)
        paths = {p.path for p in pieces if p.path}
        by_day: dict[str, Section] = {}
        seen: dict[str, tuple[str, str]] = {}
        for p in pieces:
            moment = _local(p.when)
            day = moment.strftime("%A, %d %B %Y") if moment else "Undated"
            section = by_day.get(day)
            if section is None:
                section = by_day[day] = Section(day)
                doc.sections.append(section)
            clock = moment.strftime("%H:%M") if moment else ""
            where = f" · path {p.path}" if len(paths) > 1 and p.path else ""
            if isinstance(p, NotePiece):
                section.parts.append(NotePart(p.text, f"#{p.seq} · {clock}{where}"))
                continue
            meta = f"#{p.seq} · {clock} · {p.typed}{where}" if p.typed else None
            section.parts.append(Part(p.output, heading=_heading(p.output), meta=meta))
            found = self._concept(p.output.subject)
            if found:
                seen.setdefault(found[0], found)
        self._session_map(doc, list(seen.values()), pieces)
        return doc

    # -- 3. diagrams ---------------------------------------------------------------------------------

    def _session_map(self, doc: Document, nodes: list[tuple[str, str]], pieces: list[Piece | NotePiece]) -> None:
        """One map of everything covered: the outputs' own concepts, and the concepts that `foundation`, `core`,
        `jargon` and `teach` listed (a course's plan, for instance)."""
        found = dict(nodes)

        def listed(items) -> None:
            for item in items:
                if item.concept_id:
                    found.setdefault(item.concept_id, item.label)
                listed(item.children)

        for p in pieces:
            if isinstance(p, Piece) and p.output.command in MAP_COMMANDS:
                for block in p.output.blocks:
                    if isinstance(block, ItemList):
                        listed(block.items)
        if len(found) < 2:
            return
        nodes = list(found.items())
        links = _direct(self._foundations_among(list(found)))
        doc.map = Figure("map.png", "Concept map: everything covered, foundations on the left.")
        self._diagrams["map.png"] = (doc.map, "map", nodes, links, None)

    def _output_map(self, out: Output) -> tuple[list[tuple[str, str]], list[tuple[str, str]], str] | None:
        root = self._concept(out.subject)
        root_id = root[0] if root else f"subject:{out.subject}"
        nodes: dict[str, str] = {root_id: root[1] if root else (out.subject or "")}
        links: list[tuple[str, str]] = []
        tree = False

        def node_id(item) -> str:
            return item.concept_id or f"label:{_norm(item.label)}"

        def walk(items, parent: str) -> None:
            for item in items:
                nid = node_id(item)
                nodes.setdefault(nid, item.label)
                links.append((nid, parent))
                walk(item.children, nid)

        for block in out.blocks:
            if isinstance(block, ItemList) and block.style == "tree":
                tree = True
                walk(block.items, root_id)
            elif isinstance(block, ItemList):
                for item in block.items:
                    if item.concept_id:
                        nodes.setdefault(item.concept_id, item.label)
        if not tree:
            ids = [n for n in nodes if not n.startswith(("subject:", "label:"))]
            links = _direct(self._foundations_among(ids))
        if len(nodes) < 2 or not out.subject:
            return None
        return list(nodes.items()), links, root_id

    @staticmethod
    def _timeline_events(block: ItemList) -> list[tuple[str, str]]:
        from vectorscout.documents.diagrams import year_of

        events = []
        for item in block.items:
            fields = dict(item.fields)
            when = next((fields[f] for f in DATE_FIELDS if fields.get(f)), None)
            if when is None and year_of(item.label):
                when = str(year_of(item.label))
            if when:
                events.append((when[:16], item.label))
        return events if len(events) >= 2 else []

    def _part_diagrams(self, doc: Document, with_maps: bool) -> None:
        n = 0
        for part in doc.parts():
            out = part.output
            if with_maps and out.command in MAP_COMMANDS:
                found = self._output_map(out)
                if found:
                    n += 1
                    name = f"map-{n}.png"
                    figure = Figure(name, f"Concept map: {out.subject}, foundations on the left.")
                    part.figures.append(figure)
                    self._diagrams[name] = (figure, "map", *found)
            for block in out.blocks:
                if isinstance(block, ItemList) and block.style == "timeline":
                    events = self._timeline_events(block)
                    if events:
                        n += 1
                        name = f"timeline-{n}.png"
                        figure = Figure(name, f"Timeline: {block.title or _heading(out)}.", place="bottom")
                        part.figures.append(figure)
                        self._diagrams[name] = (figure, "timeline", events)

    def _draw(self, work: Path) -> dict[str, Path]:
        from vectorscout.documents import diagrams

        assets = {}
        for name, (figure, kind, *spec) in self._diagrams.items():
            path = work / name
            if kind == "map":
                nodes, links, highlight = spec
                size = diagrams.concept_map(nodes, links, path, highlight=highlight)
            else:
                size = diagrams.timeline(spec[0], path)
            figure.width = diagrams.page_width(*size)
            assets[name] = path
        return assets

    # -- 4. images -----------------------------------------------------------------------------------

    def _images(self, doc: Document) -> tuple[dict[str, Path], list[str]]:
        from vectorscout.documents.images import BrokenImage, ImageCache

        if self.knowledge is None:
            return {}, []
        wanted: list[tuple[Part, str, str]] = []  # (part, source URL, image URL), in reading order
        urls_by_part = [(part, cited_urls(part.output)) for part in doc.parts()]
        images = self.knowledge.image_urls([u for _, urls in urls_by_part for u in urls])
        taken: set[str] = set()
        for part, urls in urls_by_part:
            for url in urls:
                image = images.get(url)
                if image and image not in taken and len(taken) < MAX_IMAGES:
                    taken.add(image)
                    wanted.append((part, url, image))
        cache = ImageCache(self.folder / ".images")
        assets: dict[str, Path] = {}
        skipped: list[str] = []
        deadline = self.clock() + IMAGE_SECONDS
        for i, (part, url, image) in enumerate(wanted, start=1):
            host = urlsplit(image).hostname or image
            path = cache.cached(image)
            if path is None:
                if self.fetch is None:
                    skipped.append(f"{host}: offline")
                    continue
                if self.clock() > deadline:
                    skipped.append(f"{host}: out of time")
                    continue
                from vectorscout.fetch.pipeline import ImageUnavailable

                left = deadline - self.clock()
                fetch = self.fetch
                try:
                    path = cache.get(image, lambda u, left=left, fetch=fetch: fetch.fetch_image(u, seconds=left))
                except (ImageUnavailable, BrokenImage) as exc:
                    skipped.append(f"{host}: {exc}")
                    continue
            source = next(s for s in part.output.sources if s.url == url)
            name = f"image-{i}.png"
            assets[name] = path
            by = source.publisher or host
            part.figures.append(Figure(name, f"Image published with “{source.title}” ({by}).", kind="image",
                                       source_url=url, width=60, place="bottom"))
        return assets, skipped

    # -- 5. build ------------------------------------------------------------------------------------

    def make(self, scope: Scope, title: str | None, *, line_outputs: list[Output], last_output: Output | None,
             path_id: int | None, path_name: str | None) -> DocResult:
        from vectorscout.documents.build import BuildError, build_pdf, free_path

        self._diagrams: dict[str, tuple] = {}
        if scope.kind == "line" and not line_outputs:
            scope.kind = "last"
        pieces, session_id, session_name = self.collect(scope, line_outputs=line_outputs,
                                                        last_output=last_output, path_id=path_id)
        outputs = [p for p in pieces if isinstance(p, Piece)]
        title = " ".join((title or "").split()) or self._default_title(scope, outputs, session_name, path_name)
        if scope.format == "study_notes":
            doc = self.study_notes(title, pieces)
        elif scope.format == "journal":
            doc = self.journal(title, pieces)
        else:
            doc = self.outputs_document(title, pieces, entries=scope.kind in ("entries", "pinned"))
        today = dt.date.today().strftime("%d %B %Y").lstrip("0")
        doc.subtitle = f"{FORMAT_NAMES[doc.format]} · {scope.describe(session_name, path_name)} · {today}"
        self._part_diagrams(doc, with_maps=doc.format == "outputs")
        if self.notify:
            self.notify("Laying out the document…")
        image_assets, skipped = self._images(doc)
        with tempfile.TemporaryDirectory(prefix="vectorscout-figures-") as work:
            assets = {**self._draw(Path(work)), **image_assets}
            data = to_data(doc)
            file = free_path(self.folder, title)
            try:
                pages = build_pdf(data, assets, file)
            except BuildError as exc:
                raise DocError(f"The PDF could not be built: {exc}") from exc
        if self.workspace is not None:
            self.workspace.record_document(title=title, file_path=str(file), scope=self._scope_key(scope, session_id,
                                                                                                    path_id),
                                           format=doc.format, session_id=session_id)
        return DocResult(file=file, title=title, format=doc.format, pages=pages, sections=len(doc.sections),
                         sources=len(data["bibliography"]), diagrams=len(self._diagrams), images=len(image_assets),
                         skipped_images=skipped, left_out=self.left_out)

    @staticmethod
    def _default_title(scope: Scope, outputs: list[Piece], session: str | None, path: str | None) -> str:
        if scope.kind == "session" and session:
            return f"{session} – {FORMAT_NAMES[scope.format].lower()}"
        if scope.kind == "path" and path:
            return f"{path} – study notes"
        return _heading(outputs[0].output) if outputs else "VectorScout notes"

    @staticmethod
    def _scope_key(scope: Scope, session_id: int | None, path_id: int | None) -> str:
        match scope.kind:
            case "entries":
                return f"entries:#{scope.start}-#{scope.end}"
            case "session":
                return f"session:{session_id}"
            case "path":
                return f"path:{path_id}"
        return scope.kind

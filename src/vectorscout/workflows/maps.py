"""Map workflow: `foundation`, `core` and `jargon` (PLAN.md Phase 6).

All three read the stored graph and make no AI calls of their own:

- `foundation` asks the graph workflow for a concept's prerequisites (which
  builds and checks the graph the first time, Phase 5–5b) and draws them as a
  numbered tree: direct prerequisites [1], [2]…, their own prerequisites
  [1.1]…, in learning order. Only confirmed links by default; `--all` adds the
  suggested ones, marked.
- `core` ranks a domain's key concepts from the graph (no AI).
- `jargon` groups a concept's neighbours: must know first, parts of it,
  related.

One-line meanings come from Wikidata's descriptions and the model's stored
reasons ("why"), so they cost nothing; every concept and link cites where it
came from.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from vectorscout.guidance.suggestions import quote
from vectorscout.knowledge.graph.store import DEFAULT_DEPTH, PrereqGraph
from vectorscout.rendering.model import Item, ItemList, Note, Output, Paragraph, Source
from vectorscout.storage.repos.concepts import ConceptRow
from vectorscout.storage.repos.graph import NewEvidence
from vectorscout.workflows.graph import GraphReport, GraphWorkflow

CORE_SIZE = 6
JARGON_PER_GROUP = 8
NEIGHBOURS_SHOWN = 3  # per field in `core`: builds on, related
SOURCES_PER_LINK = 2
# What each kind of evidence is called on screen (weak structural signals are not shown).
EVIDENCE_NAMES = {
    "ai_research": "web source", "wikipedia_lead_link": "Wikipedia intro", "wikidata_subclass": "Wikidata",
    "wikidata_instance": "Wikidata", "wikidata_part_of": "Wikidata", "wikidata_based_on": "Wikidata",
    "wikidata_uses": "Wikidata", "wikidata_facet": "Wikidata", "ai_proposal": "AI", "ai_check": "AI check",
}
SOURCE_ORDER = ("ai_research", "wikipedia_lead_link", "wikidata_subclass", "wikidata_part_of", "wikidata_based_on",
                "wikidata_uses", "wikidata_instance", "wikidata_facet")
_NOTE = re.compile(r"^(\S+) (.+?) (\S+): (.*)$")


class MapError(Exception):
    """The topic is unknown or ambiguous and nothing was chosen; the message is shown to the user."""


@dataclass
class Choice:
    """Several concepts share a name: the caller asks the user (label → concept ID)."""

    name: str
    options: dict[str, str]


class _Sources:
    """Numbers sources as they are cited, one ID per URL."""

    def __init__(self, label_of: Callable[[str], str | None] = lambda _: None) -> None:
        self.by_url: dict[str, Source] = {}
        self.label_of = label_of  # a Wikidata page's concept name, from its QID

    def cite(self, url: str, title: str, publisher: str | None = None, kind: str = "web") -> str:
        if url not in self.by_url:
            self.by_url[url] = Source(f"S{len(self.by_url) + 1}", title, url, publisher, None, kind)
        return f"[{self.by_url[url].id}]"

    def concept(self, row: ConceptRow) -> str:
        url = row.wikidata_url or row.wikipedia_url
        if not url:
            return ""
        publisher = "Wikidata" if url == row.wikidata_url else "Wikipedia"
        return self.cite(url, row.label, publisher, "concept")

    @property
    def listed(self) -> list[Source]:
        return list(self.by_url.values())


class MapWorkflow:
    def __init__(self, graphs: GraphWorkflow, notify: Callable[[str], None] | None = None) -> None:
        self.graphs = graphs
        self.notify = notify

    @property
    def graph(self):
        return self.graphs.graph

    def _sources(self) -> _Sources:
        concepts = self.graphs.knowledge.concepts

        def label_of(concept_id: str) -> str | None:
            row = concepts.get(concept_id)
            return row.label if row else None

        return _Sources(label_of)

    # -- names ---------------------------------------------------------------------------------

    def resolve(self, text: str) -> ConceptRow | Choice:
        """A typed name (or a concept ID from a drill-down) → the concept, or the choices when several share it."""
        name = text.strip().strip('"').strip()
        if not name:
            raise MapError("Name a concept, for example: foundation \"transformer\"")
        knowledge = self.graphs.knowledge
        row = knowledge.concepts.get(name)
        if row is not None:
            return row
        res = knowledge.resolve_concept(name)
        if res.concept is not None:
            return res.concept
        if res.candidates:
            return Choice(name, {f"{c.label} — {c.description or 'no description'}": c.id
                                 for c in res.candidates[:6]})
        raise MapError(f"'{name}' isn't a known concept yet. Collect sources about it first: search {quote(name)}")

    def concept(self, concept_id: str) -> ConceptRow:
        row = self.graphs.knowledge.concepts.get(concept_id)
        if row is None:
            raise MapError(f"Unknown concept {concept_id}.")
        return row

    # -- foundation ------------------------------------------------------------------------------

    def foundation(self, row: ConceptRow, *, all_links: bool = False) -> Output:
        report = self._prerequisites(row.id, DEFAULT_DEPTH, all_links=all_links)
        graph = report.graph
        out = Output(command="foundation", title=f"Foundations of {row.label}", subject=row.label, animate=True)
        sources = self._sources()
        if graph is None or not graph.edges:
            out.blocks.append(Note(f"No {'' if all_links else 'confirmed '}prerequisites for {row.label} yet."))
        else:
            out.blocks.append(Paragraph(self._order_line(graph)))
            out.blocks.append(ItemList(self._tree(graph, sources, mark=all_links), style="tree"))
        out.blocks += self._notes(report, row, all_links)
        out.sources = sources.listed
        first = f"teach {quote(row.label)}"
        out.suggestions = ([first, "learn > [1]", "foundation > [1]", f"jargon {quote(row.label)}"]
                           if graph is not None and graph.edges else [f"jargon {quote(row.label)}"])
        return out.finalize()

    def _prerequisites(self, concept_id: str, depth: int, *, all_links: bool = False) -> GraphReport:
        """The graph workflow's read, with its slow steps announced (first use of a concept: the model, web
        research and checks; later uses read the stored graph)."""
        self.graphs.progress = self.notify
        try:
            return self.graphs.prerequisites(concept_id, depth, all_links=all_links)
        finally:
            self.graphs.progress = None

    @staticmethod
    def _order_line(graph: PrereqGraph) -> str:
        labels = [graph.concepts[c].label for c in graph.order if c in graph.concepts]
        return "Learning order: " + " → ".join(labels)

    def _tree(self, graph: PrereqGraph, sources: _Sources, *, mark: bool) -> list[Item]:
        rank = {c: i for i, c in enumerate(graph.order)}
        by_post: dict[str, list] = {}
        for e in graph.edges:
            by_post.setdefault(e.to_concept, []).append(e)

        def node(edge, depth: int) -> Item:
            row = graph.concepts[edge.from_concept]
            item = self._item(row, graph.evidence.get(edge.id, []), sources,
                              suggested=mark and edge.id not in graph.confirmed)
            if depth < DEFAULT_DEPTH:
                item.children = [node(e, depth + 1) for e in sorted(by_post.get(row.id, []),
                                                                       key=lambda e: rank.get(e.from_concept, 0))]
            return item

        direct = sorted(by_post.get(graph.target.id, []), key=lambda e: rank.get(e.from_concept, 0))
        return [node(e, 1) for e in direct]

    def _item(self, row: ConceptRow, evidence: list[NewEvidence], sources: _Sources, *, suggested: bool) -> Item:
        item = Item(label=row.label, body=_description(row, sources), concept_id=row.id)
        why = _why(evidence)
        if why:
            item.fields.append(("why", why))
        cited = self._evidence_line(evidence, sources)
        if suggested:
            cited = f"suggested, not confirmed · {cited}" if cited else "suggested, not confirmed"
        if cited:
            item.fields.append(("from", cited))
        return item

    @staticmethod
    def _evidence_line(evidence: list[NewEvidence], sources: _Sources) -> str:
        kinds = {e.kind for e in evidence if not (e.kind.startswith("ai_") and e.weight < 1.0)}
        parts: list[str] = []
        if "ai_proposal" in kinds or "ai_check" in kinds:
            parts.append("AI")
        urls = 0
        for kind in SOURCE_ORDER:
            for ev in evidence:
                if ev.kind != kind or not ev.source_url.startswith("https://") or urls >= SOURCES_PER_LINK:
                    continue
                title, publisher = _page(ev.source_url)
                if publisher == "Wikidata":
                    title = sources.label_of(title) or title
                marker = sources.cite(ev.source_url, title, publisher)
                name = EVIDENCE_NAMES[kind]
                parts.append(f"{name} {marker}")
                urls += 1
                break
        return " · ".join(dict.fromkeys(parts))

    def _notes(self, report: GraphReport, row: ConceptRow, all_links: bool) -> list[Note]:
        notes: list[Note] = []
        graph = report.graph
        if graph is not None and graph.suggested and not all_links:
            n = graph.suggested
            notes.append(Note(f"{n} more suggested link{'s' if n != 1 else ''} (one source only): "
                              f"foundation {quote(row.label)} --all"))
        if self.graphs.ai_off:
            notes.append(Note("AI is off: showing links Wikidata and Wikipedia support. Set an AI key for the "
                              "model's proposals and confirmed links."))
            if graph is not None and graph.pending:
                notes.append(Note(f"{graph.pending} uncertain link{'s' if graph.pending != 1 else ''} not shown."))
        elif not self.graphs.can_search:
            notes.append(Note("Web search is off: links are confirmed by Wikidata and Wikipedia instead "
                              "(set a Tavily key for web research)."))
        notes += [Note(p, "warning") for p in report.problems]
        return notes

    # -- core ------------------------------------------------------------------------------------

    def core(self, row: ConceptRow) -> Output:
        ranked = self.graph.core_concepts(row.id, n=CORE_SIZE)
        out = Output(command="core", title=f"Key concepts of {row.label}", subject=row.label)
        sources = self._sources()
        if not ranked:
            out.blocks.append(Note(f"No key concepts known for {row.label} yet. Its prerequisites instead: "
                                   f"foundation {quote(row.label)}"))
            out.suggestions = [f"foundation {quote(row.label)}"]
            return out.finalize()
        rows = self.graphs.knowledge.concepts.get_many(r.concept_id for r in ranked)
        items = []
        for r in ranked:
            member = rows.get(r.concept_id)
            if member is None:
                continue
            item = Item(label=member.label, body=_description(member, sources), concept_id=member.id)
            near = self.graph.relations(member.id)
            labels = self.graphs.knowledge.concepts.get_many(near["prerequisites"][:NEIGHBOURS_SHOWN]
                                                             + near["related"][:NEIGHBOURS_SHOWN])
            for key, field in (("builds on", "prerequisites"), ("related", "related")):
                names = [labels[c].label for c in near[field][:NEIGHBOURS_SHOWN] if c in labels]
                if names:
                    item.fields.append((key, ", ".join(names)))
            if r.doc_count:
                item.fields.append(("in your sources", f"{r.doc_count} document{'s' if r.doc_count != 1 else ''}"))
            items.append(item)
        out.blocks.append(ItemList(items, style="list"))
        out.sources = sources.listed
        out.suggestions = ["foundation > [1]", "teach > [1]", "jargon > [1]"]
        return out.finalize()

    # -- jargon ----------------------------------------------------------------------------------

    def jargon(self, row: ConceptRow) -> Output:
        report = self._prerequisites(row.id, 1)
        near = self.graph.relation_edges(row.id)
        sources = self._sources()
        out = Output(command="jargon", title=f"Vocabulary of {row.label}", subject=row.label)
        first: list[str] = []
        if report.graph is not None:
            first = [c for c in report.graph.order if c != row.id]
        groups = [("Must know first", first, {}), ("Parts of it", list(near["parts"]), near["parts"]),
                  ("Related", list(near["related"]), near["related"])]
        seen = {row.id}
        concepts = self.graphs.knowledge.concepts.get_many({c for _, ids, _ in groups for c in ids})
        notes = self.graph.evidence([e for _, _, edges in groups for e in edges.values()])
        for title, ids, edges in groups:
            items = []
            for cid in ids:
                if cid in seen or cid not in concepts or len(items) >= JARGON_PER_GROUP:
                    continue
                seen.add(cid)
                item = Item(label=concepts[cid].label, body=_description(concepts[cid], sources), concept_id=cid)
                why = _relation_note(notes.get(edges.get(cid, -1), []), cid, row.label)
                if why:
                    item.fields.append(("how", why))
                items.append(item)
            if items:
                out.blocks.append(ItemList(items, title=title, style="list"))
        if not out.blocks:
            out.blocks.append(Note(f"No terms linked to {row.label} yet."))
        out.blocks += [Note(p, "warning") for p in report.problems]
        out.sources = sources.listed
        out.suggestions = ["explain > [1]", f"foundation {quote(row.label)}", f"teach {quote(row.label)}"]
        return out.finalize()


def _description(row: ConceptRow, sources: _Sources) -> str:
    marker = sources.concept(row)
    text = (row.description or "").strip()
    if not text:
        return marker
    return f"{text} {marker}".strip()


def _why(evidence: list[NewEvidence]) -> str:
    """The model's reason for a foundation link ("A before B: <why>"), research first."""
    for kind in ("ai_research", "ai_proposal"):
        for ev in evidence:
            if ev.kind == kind and ev.weight >= 1.0 and ": " in ev.detail:
                return ev.detail.split(": ", 1)[1].strip()
    return ""


def _relation_note(evidence: list[NewEvidence], other: str, target_label: str) -> str:
    """The model's note on a related link ("<other> variant of <target>: <why>") in plain words."""
    for ev in evidence:
        if ev.kind not in ("ai_proposal", "ai_research"):
            continue
        m = _NOTE.match(ev.detail)
        if m is None:
            continue
        first, relation, _, why = m.groups()
        if first == other and relation not in ("before", "not named as related to"):
            return f"{relation} {target_label}: {why}"
    return ""


def _page(url: str) -> tuple[str, str]:
    """A readable title and publisher for a cited page."""
    parts = urlsplit(url)
    host = parts.hostname or url
    if host.endswith("wikipedia.org"):
        return unquote(parts.path.rsplit("/", 1)[-1]).replace("_", " "), "Wikipedia"
    if host.endswith("wikidata.org"):
        return unquote(parts.path.rsplit("/", 1)[-1]), "Wikidata"
    tail = unquote(parts.path.rstrip("/").rsplit("/", 1)[-1]).replace("-", " ").replace("_", " ")
    return (tail or host), host.removeprefix("www.")

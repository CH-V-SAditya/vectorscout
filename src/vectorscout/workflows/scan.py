"""`scan` and `focus <topic>`: the most important recent updates from followed sources (docs/API_FLOW.md §6.3).

1. Poll the sources that are due (nothing due → no request at all), store new
   items keyword-indexed, and drop old arXiv-list papers nobody used.
2. Group recent items into stories: the same news from several sources is one
   story; a story close to an earlier one is marked "UPDATE: builds on …".
3. Rank stories without AI (sources covering it, source weight, upvotes,
   recency) and keep a shortlist of 8.
4. Stories without a card get one batched small-model call; cards are stored
   with the story, so a story is never paid for twice.
5. Show the top 3–5 as cards, each with its source, date and link.

`focus` keeps only items that name the topic (or one of its concept's names),
over the last 7 days, and never pads with unrelated items.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from vectorscout.ai import prompts
from vectorscout.ai.answers import StoryCards
from vectorscout.ai.client import AIClient, AIError, AIUnavailable
from vectorscout.ai.templates import template_for
from vectorscout.fetch.normalize import clean_text
from vectorscout.fetch.pipeline import FetchPipeline
from vectorscout.fetch.scheduler import iso
from vectorscout.knowledge import stories
from vectorscout.knowledge.api import KnowledgeAPI
from vectorscout.rendering.model import Item, ItemList, Note, Output, Source
from vectorscout.storage.repos.stories import StoryRow
from vectorscout.workflows.concepts import ConceptWorkflow

SCAN_WINDOW_H = 48
FOCUS_WINDOW_H = 7 * 24
HISTORY_H = 14 * 24  # earlier stories a new one may merge with or build on
SHOW_MIN, SHOW_MAX = 3, 5
PRUNE_DAYS = 30
RELEVANCE_ORDER = {"High": 0, "Medium": 1, "Low": 2, None: 3}


class ScanError(Exception):
    """scan or focus cannot run; the message is shown to the user."""


@dataclass
class RefreshReport:
    due: int = 0
    polled: list[str] = field(default_factory=list)
    not_modified: list[str] = field(default_factory=list)
    new_items: int = 0
    problems: list[str] = field(default_factory=list)


@dataclass
class Shown:
    story: StoryRow
    card: dict | None
    source: Source
    sources: list[str]
    follows: StoryRow | None = None


class ScanWorkflow:
    def __init__(self, knowledge: KnowledgeAPI, fetch: FetchPipeline | None, ai: AIClient | None,
                 concepts: ConceptWorkflow | None = None, now=lambda: datetime.now(UTC)) -> None:
        self.knowledge = knowledge
        self.fetch = fetch
        self.ai = ai
        self.concepts = concepts
        self.now = now
        self.template = template_for("scan")

    def _since(self, hours: float) -> str:
        return iso(self.now() - timedelta(hours=hours))

    # -- steps --------------------------------------------------------------------------

    def refresh(self) -> RefreshReport:
        report = RefreshReport()
        if self.fetch is None:
            report.problems.append("Fetching is unavailable; using stored items.")
            return report
        polled = self.fetch.poll_due()
        report.due = polled.due - len(polled.skipped)
        report.polled, report.not_modified = polled.polled, polled.not_modified
        report.problems += polled.problems
        if report.due > 1 and polled.unanswered == report.due:
            # no due source's host answered at all (not an HTTP error): one line instead of one per source
            report.problems = [f"None of your {report.due} due sources could be reached; you may be offline. "
                               "Showing what is already stored."]
        if polled.documents:
            stored = self.knowledge.store_feed_items(polled.documents)
            report.new_items = sum(r.created for r in stored.values())
        self.knowledge.prune_feed_papers(PRUNE_DAYS)
        return report

    def write_cards(self, story_rows: list[StoryRow]) -> tuple[dict[int, dict], str | None]:
        """One small-model call for the stories without a card. Returns ({story id: card}, problem)."""
        cards = {s.id: s.summary for s in story_rows if s.summary}
        todo = [s for s in story_rows if not s.summary]
        if not todo:
            return cards, None
        if self.ai is None:
            return cards, "Summaries skipped: the AI client is not available."
        evidence = self.knowledge.lead_evidence([s.lead_document_id for s in todo])
        sid_of_doc = {ne.evidence.document.id: ne.id for ne in prompts.number_evidence(evidence)}
        wanted = {sid_of_doc[s.lead_document_id]: s for s in todo if s.lead_document_id in sid_of_doc}
        if not wanted:
            return cards, None
        task = ("Write one card for each of these stories: " + ", ".join(wanted) +
                ". Each story is the numbered evidence with that ID.")

        def check(answer: StoryCards) -> list[str]:
            got = [c.story for c in answer.cards]
            problems = [f"{s} is not one of the stories" for s in got if s not in wanted]
            missing = [s for s in wanted if s not in got]
            if missing:
                problems.append("missing cards for " + ", ".join(missing))
            if len(got) != len(set(got)):
                problems.append("one card per story only")
            return problems

        try:
            result = self.ai.ask(self.template, StoryCards, evidence, task, check=check)
        except AIUnavailable as exc:
            return cards, f"Summaries skipped. {exc}"
        except AIError as exc:
            return cards, f"Summaries not shown: {exc}"
        rows = []
        for card in result.answer.cards:
            story = wanted[card.story]
            data = {"headline": card.headline, "why": card.why_it_matters,
                    "details": [d for d in card.details if d.strip()][:5]}
            rows.append((story.id, data, card.category, card.relevance, result.model))
            cards[story.id] = data
            story.category, story.relevance = card.category, card.relevance
        self.knowledge.save_story_summaries(rows)
        return cards, None

    def _link_concepts(self, story_rows: list[StoryRow]) -> None:
        if self.concepts is None:
            return
        ids = [d for s in story_rows for d in s.document_ids]
        if ids:
            self.concepts.link(document_ids=ids)

    def _show(self, ranked: list[int], *, keep_low: bool) -> tuple[list[Shown], list[str]]:
        rows = self.knowledge.stories(ranked)
        shortlist = [rows[s] for s in ranked if s in rows]
        cards, problem = self.write_cards(shortlist)
        self._link_concepts(shortlist)
        order = {sid: i for i, sid in enumerate(ranked)}
        chosen = sorted(shortlist, key=lambda s: (RELEVANCE_ORDER.get(s.relevance, 3), order[s.id]))
        if cards:
            strong = [s for s in chosen if s.relevance != "Low"]
            weak = [s for s in chosen if s.relevance == "Low"]
            chosen = strong[:SHOW_MAX]
            if keep_low and len(chosen) < SHOW_MIN:
                chosen += weak[:SHOW_MIN - len(chosen)]
        else:
            chosen = chosen[:SHOW_MAX]
        docs = self.knowledge.documents([s.lead_document_id for s in chosen])
        names = self.knowledge.source_names([s.lead_document_id for s in chosen])
        followed = self.knowledge.stories([s.follows_story_id for s in chosen if s.follows_story_id])
        shown = []
        for n, story in enumerate(chosen, 1):
            doc = docs.get(story.lead_document_id)
            if doc is None:
                continue  # citation contract: no card without a stored document
            source = Source(id=f"S{n}", title=doc.title, url=doc.url, publisher=doc.publisher,
                            date=(doc.published_at or doc.fetched_at or "")[:10] or None, kind=doc.kind)
            shown.append(Shown(story, cards.get(story.id), source, names.get(doc.id, []),
                               followed.get(story.follows_story_id) if story.follows_story_id else None))
        self.knowledge.mark_stories_shown([s.story.id for s in shown])
        return shown, [problem] if problem else []

    # -- the commands -----------------------------------------------------------------------

    def run_scan(self) -> Output:
        self.knowledge.warm_up()
        if self.ai is not None:
            self.ai.warm_up()
        report = self.refresh()
        self.knowledge.build_stories(self._since(SCAN_WINDOW_H), history_since=self._since(HISTORY_H))
        candidates = self.knowledge.recent_story_ids(self._since(SCAN_WINDOW_H))
        signals = self.knowledge.story_signals(candidates)
        signals = {sid: sig for sid, sig in signals.items() if _within(sig.latest, self.now(), SCAN_WINDOW_H)}
        ranked = stories.rank(signals, self.now(), SCAN_WINDOW_H)
        out = Output(command="scan", title="Scan: the latest in AI", subject=None)
        if not ranked:
            out.blocks.append(Note("No new updates from your sources in the last 48 hours.", "warning"))
            out.blocks.append(Note(_activity(report, 0)))
            out.blocks.extend(Note(p, "warning") for p in report.problems)
            return out
        shown, problems = self._show(ranked, keep_low=True)
        _render(out, shown)
        if shown:
            out.subject = shown[0].card["headline"] if shown[0].card else shown[0].story.title
        out.blocks.append(Note(_activity(report, len(signals))))
        out.blocks.extend(Note(p, "warning") for p in report.problems + problems)
        return out

    def run_focus(self, topic: str) -> Output:
        topic = clean_text(topic).strip("\"'")
        if not topic:
            raise ScanError('Give a topic, for example: focus "agents"')
        self.knowledge.warm_up()
        if self.ai is not None:
            self.ai.warm_up()
        report = self.refresh()
        doc_ids = self.knowledge.documents_about(topic, self._since(FOCUS_WINDOW_H))
        out = Output(command="focus", title=f"Focus: {topic}", subject=topic)
        if not doc_ids:
            out.blocks.append(Note(f'Nothing from your sources in the last 7 days mentions "{topic}".', "warning"))
            out.blocks.append(Note(_activity(report, 0)))
            out.blocks.extend(Note(p, "warning") for p in report.problems)
            return out
        self.knowledge.build_stories(self._since(FOCUS_WINDOW_H), ids=doc_ids, include_list_only=True,
                                     history_since=self._since(HISTORY_H))
        story_of = self.knowledge.stories_of(doc_ids)
        match_rank: dict[int, int] = {}
        for pos, doc_id in enumerate(doc_ids):
            if doc_id in story_of:
                match_rank.setdefault(story_of[doc_id], pos)
        signals = self.knowledge.story_signals(list(match_rank))
        boost = {sid: 1.5 * (1 - pos / max(len(doc_ids), 1)) for sid, pos in match_rank.items()}
        ranked = stories.rank(signals, self.now(), FOCUS_WINDOW_H, boost)
        shown, problems = self._show(ranked, keep_low=False)
        _render(out, shown)
        out.blocks.append(Note(_activity(report, len(match_rank), topic=topic)))
        out.blocks.extend(Note(p, "warning") for p in report.problems + problems)
        return out


def _within(when: str | None, now: datetime, hours: float) -> bool:
    if not when:
        return True
    try:
        dt = datetime.fromisoformat(when.replace("Z", "+00:00"))
    except ValueError:
        return True
    return (now - dt.astimezone(UTC)).total_seconds() <= hours * 3600


def _render(out: Output, shown: list[Shown]) -> None:
    items = []
    for s in shown:
        card = s.card or {}
        body = card.get("why") or ""
        details = card.get("details") or []
        if details:
            body = (body + "\n" if body else "") + "\n".join(f"• {d}" for d in details)
        fields = [("source", f"[{s.source.id}] " + (", ".join(s.sources) or s.source.publisher or ""))]
        if s.source.date:
            fields.append(("date", s.source.date))
        if s.story.category:
            fields.append(("category", f"{s.story.category} · relevance {s.story.relevance}"))
        if s.follows is not None:
            fields.append(("UPDATE", f"builds on “{s.follows.title}”"))
        items.append(Item(card.get("headline") or s.story.title, body, fields))
        out.sources.append(s.source)
    if items:
        out.blocks.append(ItemList(items, style="cards"))


def _activity(report: RefreshReport, stories_seen: int, topic: str | None = None) -> str:
    parts = []
    if report.due:
        checked = len(report.polled) + len(report.not_modified)
        parts.append(f"Checked {checked} of {report.due} due source{'s' if report.due != 1 else ''}")
        parts.append(f"{report.new_items} new item{'s' if report.new_items != 1 else ''}")
    else:
        parts.append("No source was due; used stored items")
    noun = f"stor{'ies' if stories_seen != 1 else 'y'}"
    parts.append(f"{stories_seen} {noun} " + (f'about "{topic}"' if topic else "in the last 48 hours"))
    text = "; ".join(parts) + "."
    return text[0].upper() + text[1:]

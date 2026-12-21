"""Research commands: `expand`, `archive`, `whatif` and `scan week` (PLAN.md Phase 10; docs/API_FLOW.md §6.8).

Each is a fixed workflow: fetch (rate-limited; a search repeated within 24 hours is answered from the stored
results), store and index what was found, choose the evidence without AI, then ONE mid-model call whose reply
is checked (citations, shape, dates) and asked again once if it fails. Answers are saved with a fingerprint of
their evidence, so the same evidence is never paid for twice.

- expand <concept>: arXiv and Semantic Scholar, posts from followed sources, the concept's Wikipedia
  introduction → the passages that mention the concept most and the library's best matches → one explanation
  that combines them (at least three different sources cited when there are three).
- archive <domain>: Semantic Scholar's older, widely cited papers on the domain (published at least five years
  ago, cited 100 times or more) and the domain's key concepts that Wikidata dates → milestones in time order;
  each period must match the dates of the sources it cites.
- whatif <idea>: the idea's known concepts (dictionary, no AI) → searches for the idea and for pairs of its
  concepts; a long idea, or one with fewer than two known concepts, is first turned into 2 or 3 short searches
  by one small-model call (remembered for good). When those find fewer than five papers, ONE more small call
  proposes broader searches, and the workflow stops there. One web search when a Tavily key is set → the
  library's closest documents → related work and a cautious status, with the list of what was searched.
- scan week: the week's stories (built as `scan` builds them) → grouped into trends by their opening
  paragraphs' vectors (no AI) → what is changing, per trend, citing only that trend's stories.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import combinations

from vectorscout.ai import prompts
from vectorscout.ai.answers import ArchiveAnswer, ExpandAnswer, SearchPlan, WeekAnswer, WhatIfAnswer
from vectorscout.ai.errors import AIError, AIUnavailable
from vectorscout.ai.templates import template_for
from vectorscout.fetch.adapters.base import AdapterError
from vectorscout.fetch.http import FetchError
from vectorscout.fetch.limiter import RateLimited
from vectorscout.fetch.normalize import clean_text
from vectorscout.fetch.pipeline import PROVIDER_NAMES, PROVIDERS, describe
from vectorscout.fetch.scheduler import iso
from vectorscout.guidance.suggestions import quote
from vectorscout.knowledge import stories
from vectorscout.knowledge.dictionary import normalize
from vectorscout.knowledge.retrieval import Evidence
from vectorscout.rendering.citations import CITATION_RE, answer_problems
from vectorscout.rendering.model import Block, Heading, Item, ItemList, Note, Output, Paragraph
from vectorscout.storage.repos import concepts as concept_repo
from vectorscout.storage.repos.documents import DocumentRow
from vectorscout.workflows.concept_commands import Answering, ConceptCommands, Gathered, Subject, _loose, _marked

MEMO_SECONDS = 24 * 3600
RESULTS_PER_PROVIDER = 20

EXPAND_MENTIONS = 6  # passages that mention the concept most, from the whole library
EXPAND_MATCHES = 10  # the library's best keyword + vector matches
EXPAND_MAX = 14  # evidence passages in all
EXPAND_PER_DOC = 2
MIN_SOURCES = 3  # an expansion combines at least this many sources (fewer only when fewer exist)

ARCHIVE_MIN_AGE_Y = 5
ARCHIVE_MIN_CITATIONS = 100
ARCHIVE_PAPERS = 12
ARCHIVE_CONCEPTS = 6
ARCHIVE_RANKED = 30  # the domain's key concepts considered for a Wikidata date
ARCHIVE_MIN_SOURCES = 3  # fewer dated sources than this: no call
PERIOD_SLACK_Y = 2  # a milestone's period may start this many years from the sources it cites

WHATIF_CONCEPTS = 4
WHATIF_QUERIES = 3  # the idea itself and up to two pairs of its concepts
WHATIF_POSTS = 5
WHATIF_K = 10
WHATIF_WEB = 3
WHATIF_PLAN_WORDS = 6  # a longer idea (or one with fewer than 2 known concepts) is planned by a small call
WHATIF_MIN_PAPERS = 5  # fewer papers than this from the first searches: one broader round, never more
PLAN_WORDS = (2, 6)  # each planned search has this many words
QUERY_PLAN = "query_plan"  # ai_decisions kind

WEEK_HOURS = 7 * 24
HISTORY_HOURS = 14 * 24
WEEK_STORIES = 40
TREND_EVIDENCE = 3  # stories per trend shown to the model

_YEAR = re.compile(r"\b(1[89]\d\d|20\d\d)\b")
ABSOLUTE = re.compile(
    r"\b(first[- ]ever|never been (?:done|tried|proposed|built)|no one has|nobody has|(?:completely|entirely|"
    r"truly) (?:new|novel|original)|unprecedented|groundbreaking|revolutionary)\b", re.IGNORECASE)


class ResearchError(Exception):
    """A research command cannot run; the message is shown to the user."""


@dataclass
class Fetched:
    """What the fetching step did, for the activity line and warnings."""

    ids: list[int] = field(default_factory=list)  # documents found, in order
    fetched: dict[str, int] = field(default_factory=dict)  # provider → results returned
    reused: set[str] = field(default_factory=set)  # providers answered from the 24-hour memo
    created: int = 0
    posts: int = 0
    web: int = 0
    queries: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def problem(self, text: str) -> None:
        if text not in self.problems:
            self.problems.append(text)

    def found(self, ids: list[int]) -> None:
        for i in ids:
            if i not in self.ids:
                self.ids.append(i)


class ResearchWorkflow:
    def __init__(self, engine: ConceptCommands, concepts=None, scan=None,
                 notify: Callable[[str], None] | None = None,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.engine = engine  # the concept commands' answer step: cache, one checked call, sources
        self.concepts = concepts  # ConceptWorkflow: links concepts in what was found
        self.scan = scan  # ScanWorkflow, for `scan week`
        self.notify = notify
        self.now = now

    @property
    def knowledge(self):
        return self.engine.knowledge

    @property
    def fetch(self):
        return self.engine.fetch

    @property
    def graph(self):
        return self.engine.graph

    def _say(self, text: str) -> None:
        if self.notify is not None:
            self.notify(text)

    def _warm_up(self) -> None:
        self.knowledge.warm_up()  # the embedding model loads while the providers answer
        if self.engine.ai is not None:
            self.engine.ai.warm_up()

    # -- fetching ----------------------------------------------------------------------------------

    def _papers(self, query: str, path_id: int | None, added_by: str, got: Fetched,
                terms: list[str] | None = None) -> list[int]:
        """arXiv and Semantic Scholar on a query (each once a day at most), stored and linked to the path.

        `terms`: arXiv must match each term, not the whole query as one phrase (see FetchPipeline.search_papers).
        """
        got.queries.append(query)
        ids: list[int] = []
        to_fetch = []
        for provider in PROVIDERS:
            memo = self.knowledge.recent_search(provider, query, MEMO_SECONDS)
            if memo is None:
                to_fetch.append(provider)
                continue
            got.reused.add(provider)
            ids += memo
            if path_id is not None and memo:
                self.knowledge.link_documents(path_id, memo, added_by)
        if to_fetch and self.fetch is None:
            got.problem("Fetching is unavailable; using the sources already stored.")
        elif to_fetch:
            for result in self.fetch.search_papers(query, limit=RESULTS_PER_PROVIDER, providers=tuple(to_fetch),
                                                   terms=terms):
                if result.problem:
                    got.problem(result.problem)
                    continue
                stored = self.knowledge.store_documents(result.documents, path_id, added_by)
                self.knowledge.remember_search(result.provider, query, stored.ids)
                got.fetched[result.provider] = got.fetched.get(result.provider, 0) + len(result.documents)
                got.created += stored.created
                ids += stored.ids
        got.found(ids)
        return ids

    def _posts(self, name: str, path_id: int | None, added_by: str, got: Fetched, limit: int = 10) -> list[int]:
        """Stored posts from followed sources that name the topic (no request)."""
        ids = self.knowledge.posts_about(name, limit=limit)
        if ids and path_id is not None:
            self.knowledge.link_documents(path_id, ids, added_by)
        got.posts += len([i for i in ids if i not in got.ids])
        got.found(ids)
        return ids

    def _link(self, got: Fetched) -> None:
        """Concepts in what was found (dictionary first; the ambiguous names in one small call, as `search`)."""
        if self.concepts is None or not got.ids:
            return
        summary = self.concepts.link(document_ids=got.ids)
        for p in summary.problems:
            got.problem(p)

    def _answer(self, job: Answering, gathered: Gathered, got: Fetched, refresh: bool) -> Output:
        out = self.engine.answer(job, gathered, refresh=refresh)
        out.blocks += [Note(p, "warning") for p in got.problems]
        out.blocks.append(Note(_activity(got)))
        return out

    # -- expand --------------------------------------------------------------------------------------

    def expand(self, subject: Subject, path_id: int | None, *, refresh: bool = False) -> Output:
        label = subject.label
        self._warm_up()
        got = Fetched()
        self._say(f"Searching arXiv and Semantic Scholar for {label}…")
        self._papers(label, path_id, "expand", got)
        self._posts(label, path_id, "expand", got)
        self._link(got)
        gathered = self.engine.gather(subject, None, EXPAND_MENTIONS)  # Wikipedia intro + passages naming it
        gathered.evidence = _spread(gathered.evidence + self.knowledge.retrieve(label, None, k=EXPAND_MATCHES),
                                    EXPAND_MAX, EXPAND_PER_DOC)
        q = quote(label)
        job = Answering(cache_as="expand", key=subject.key, template="expand", schema=ExpandAnswer,
                        check=_check_expand, task=f'expand "{label}": one explanation that combines the sources',
                        layout=_expand_layout, title=f"Expand: {label}", subject=subject,
                        suggestions=[f"working {q}", f"foundation {q}", f"whatif {q}"])
        if not gathered.evidence:
            return self._nothing("expand", label, got, f"No source covers {label} yet")
        return self._answer(job, gathered, got, refresh)

    # -- archive -------------------------------------------------------------------------------------

    def archive(self, subject: Subject, path_id: int | None, *, refresh: bool = False) -> Output:
        label = subject.label
        self._warm_up()
        got = Fetched()
        until = self.now().year - ARCHIVE_MIN_AGE_Y
        self._say(f"Looking for older, widely cited work on {label}…")
        papers = self._classics(label, until, path_id, got)
        self._link(got)
        evidence = self._dated_concepts(subject) + papers
        evidence.sort(key=lambda e: _year(e.document) or 9999)  # oldest first, as the milestones will be
        if len(evidence) < ARCHIVE_MIN_SOURCES:  # a two-point "history" is not worth a call (live run, 2026-12-21)
            why = (f"Too few dated sources on {label} turned up ({len(evidence)})" if evidence
                   else f"No older, widely cited work on {label} was found")
            out = self._nothing("archive", label, got, why)
            if got.problems and self.fetch is not None and not self.fetch.s2_api_key:
                out.blocks.insert(-1, Note("Semantic Scholar's shared public pool often turns requests away; try "
                                           "again in a few minutes, or set a free Semantic Scholar API key "
                                           "(SEMANTIC_SCHOLAR_API_KEY) for a pool of your own."))
            return out
        years = {ne.id: _year(ne.evidence.document) for ne in prompts.number_evidence(evidence)}
        q = quote(label)
        job = Answering(cache_as="archive", key=subject.key, template="archive", schema=ArchiveAnswer,
                        check=lambda a, allowed: _check_archive(a, allowed, years),
                        task=f'archive "{label}": how the field got here, as dated milestones',
                        layout=self._archive_layout, title=f"Archive: {label}", subject=subject,
                        suggestions=["deep > [1]", "expand > [1]", f"core {q}"])
        return self._answer(job, Gathered(evidence), got, refresh)

    def _classics(self, label: str, until: int, path_id: int | None, got: Fetched) -> list[Evidence]:
        """Semantic Scholar's older, widely cited papers (one request a day per domain), oldest first."""
        key = f"archive {until} {label}"
        got.queries.append(label)
        ids = self.knowledge.recent_search("semantic_scholar", key, MEMO_SECONDS)
        if ids is not None:
            got.reused.add("semantic_scholar")
            if path_id is not None and ids:
                self.knowledge.link_documents(path_id, ids, "archive")
        elif self.fetch is None:
            got.problem("Fetching is unavailable; using the sources already stored.")
            ids = []
        else:
            result = self.fetch.search_classics(label, until_year=until, min_citations=ARCHIVE_MIN_CITATIONS)
            if result.problem:
                got.problem(result.problem)
                ids = []
            else:
                stored = self.knowledge.store_documents(result.documents, path_id, "archive")
                self.knowledge.remember_search("semantic_scholar", key, stored.ids)
                got.fetched["semantic_scholar"] = len(result.documents)
                got.created += stored.created
                ids = stored.ids
        got.found(ids)
        docs = self.knowledge.documents(ids)
        old = [i for i in ids if i in docs and (_year(docs[i]) or until + 1) <= until][:ARCHIVE_PAPERS]
        return self.knowledge.lead_evidence(old)

    def _dated_concepts(self, subject: Subject) -> list[Evidence]:
        """The domain and its key concepts that Wikidata dates (inception or discovery), as evidence."""
        if subject.concept is None or self.graph is None:
            return []
        domain = subject.concept.id
        # Only key concepts the stored sources mention: the hierarchy alone also reaches loosely related ones.
        ids = [domain] + [r.concept_id for r in self.graph.core_concepts(domain, n=ARCHIVE_RANKED) if r.doc_count]
        bundle = self.graph.bundle()
        dated = [(bundle[c].year, c) for c in dict.fromkeys(ids) if c in bundle and bundle[c].year]
        rows = self.knowledge.concepts.get_many(c for _, c in dated)
        out = []
        for year, cid in sorted(dated)[:ARCHIVE_CONCEPTS]:
            row = rows.get(cid)
            if row is None or not row.wikidata_url:
                continue
            doc = DocumentRow(-1, "encyclopedia", f"{row.label} (Wikidata)", row.wikidata_url, "Wikidata", [],
                              str(year), None, {})
            text = f"{row.label}: {row.description or 'no description'}. Wikidata dates it to {year}."
            out.append(Evidence(doc, -1, text, 0.0))
        return out

    def _archive_layout(self, a: ArchiveAnswer) -> list[Block]:
        ordered = sorted(a.milestones, key=lambda m: period_start(m.period) or 9999)  # time order, whatever came
        items = []
        for m in ordered:
            res = self.knowledge.resolve_concept(m.concept, fuzzy=False)
            items.append(Item(m.concept, body=f"{m.why_it_mattered}\nNext: {m.what_came_next}",
                              fields=[("period", m.period)], concept_id=res.concept.id if res.concept else None))
        return [Paragraph(a.summary), ItemList(items, title="Milestones", style="timeline")]

    # -- whatif --------------------------------------------------------------------------------------

    def whatif(self, idea: str, path_id: int | None, *, refresh: bool = False) -> Output:
        idea = clean_text(idea).strip("\"'").strip()
        if not idea:
            raise ResearchError('Describe the idea, for example: whatif "RAG with a prerequisite graph"')
        self._warm_up()
        got = Fetched()
        names = self.idea_concepts(idea)
        searches = self._queries(idea, names, got)
        papers: set[int] = set()
        for query, terms in searches:
            self._say(f"Searching for {query}…")
            papers.update(self._papers(query, path_id, "whatif", got, terms))
        if len(papers) < WHATIF_MIN_PAPERS:  # the one bounded extra round
            for query in self._plan(idea, got, tried=[q for q, _ in searches]):
                self._say(f"Searching more broadly: {query}…")
                self._papers(query, path_id, "whatif", got, query.split())
        for name in names:
            self._posts(name, path_id, "whatif", got, limit=WHATIF_POSTS)
        self._link(got)
        evidence = self.knowledge.retrieve(idea, None, k=WHATIF_K) + self._web(idea, got)
        subject = Subject(idea)
        if not evidence:
            return self._nothing("whatif", idea, got, "Nothing related was found")
        numbered = {ne.id: ne for ne in prompts.number_evidence(evidence)}
        job = Answering(cache_as="whatif", key=subject.key, template="whatif", schema=WhatIfAnswer,
                        check=_check_whatif, task=f'whatif "{idea}": does this idea already exist?',
                        layout=lambda a: _whatif_layout(a, numbered), title=f"What if: {idea}", subject=subject,
                        suggestions=["expand > [1]", "learn > [1]", f"search {quote(idea)}"])
        out = self._answer(job, Gathered(evidence), got, refresh)
        out.blocks.insert(len(out.blocks) - 1, Note(_searched(got, names)))
        return out

    def _queries(self, idea: str, names: list[str], got: Fetched) -> list[tuple[str, list[str] | None]]:
        """(query, arXiv terms): the idea as a phrase and pairs of its concepts (both must appear); a long or
        unfamiliar idea is first planned into short searches by a small call (every word must appear)."""
        fixed = ([(idea, None)] + [(f"{a} {b}", [a, b]) for a, b in combinations(names, 2)])[:WHATIF_QUERIES]
        if len(idea.split()) <= WHATIF_PLAN_WORDS and len(names) >= 2:
            return fixed
        return [(q, q.split()) for q in self._plan(idea, got)] or fixed

    def _plan(self, idea: str, got: Fetched, tried: list[str] | None = None) -> list[str]:
        """2 or 3 short searches for the idea (broader ones when `tried` found too little); [] when unavailable.

        One small-model call, remembered for good in ai_decisions, so the same idea is never planned twice.
        """
        conn = self.engine.conn
        key = hashlib.sha256(f"{'broader|' if tried else ''}{normalize(idea)}".encode()).hexdigest()
        stored = concept_repo.decision(conn, QUERY_PLAN, key)
        if stored is not None:
            return [q for q in stored.get("queries", []) if q not in (tried or [])]
        ai = self.engine.ai
        if ai is None:
            return []
        task = f"Idea: {idea}"
        if tried:
            task += ("\nThese searches found too few papers: " + "; ".join(f'"{q}"' for q in tried)
                     + "\nPropose broader searches: fewer words, the techniques' general names, different from these.")

        def check(answer: SearchPlan) -> list[str]:
            queries = _plan_queries(answer.queries, tried or [])
            return [] if len(queries) >= 2 else [
                f"give 2 or 3 searches of {PLAN_WORDS[0]} to {PLAN_WORDS[1]} plain words each"
                + (", different from the searches already tried" if tried else "")]

        try:
            result = ai.ask(template_for("plan"), SearchPlan, [], task, check=check)
        except (AIUnavailable, AIError) as exc:
            got.problem(f"Could not plan the searches ({str(exc).rstrip('.')}); searched the idea as written.")
            return []
        queries = _plan_queries(result.answer.queries, tried or [])
        concept_repo.save_decisions(conn, QUERY_PLAN, {key: {"queries": queries}}, result.model)
        return queries

    def idea_concepts(self, idea: str) -> list[str]:
        """Names of the known concepts in the idea (dictionary only; one ordinary word alone is skipped)."""
        hits = self.knowledge.concepts.dictionary().scan(idea)
        ids = [h.concept_ids[0] for h in hits if not h.weak and len(h.concept_ids) == 1]
        rows = self.knowledge.concepts.get_many(ids)
        names: list[str] = []
        for hit in hits:
            if hit.weak:
                continue
            name = rows[hit.concept_ids[0]].label if len(hit.concept_ids) == 1 and hit.concept_ids[0] in rows \
                else hit.surface
            if name.lower() not in {n.lower() for n in names}:
                names.append(name)
        return names[:WHATIF_CONCEPTS]

    def _web(self, idea: str, got: Fetched) -> list[Evidence]:
        """One Tavily search (one credit) when a key is set: products and projects papers do not cover."""
        if self.fetch is None or not self.fetch.can_search_web:
            return []
        from vectorscout.workflows.concept_research import web_evidence

        try:
            results = self.fetch.search_web(idea, WHATIF_WEB)
        except (RateLimited, FetchError, AdapterError) as exc:
            got.problem(describe("tavily", exc))
            return []
        got.web = len(results)
        return web_evidence(results)

    # -- scan week -----------------------------------------------------------------------------------

    def scan_week(self) -> Output:
        if self.scan is None:
            raise ResearchError("`scan week` needs the database, which is unavailable in this run.")
        self._warm_up()
        now = self.scan.now()
        since = iso(now - timedelta(hours=WEEK_HOURS))
        self._say("Checking your sources and grouping the week's stories…")
        report = self.scan.refresh()
        self.knowledge.build_stories(since, history_since=iso(now - timedelta(hours=HISTORY_HOURS)))
        signals = self.knowledge.story_signals(self.knowledge.recent_story_ids(since))
        signals = {sid: sig for sid, sig in signals.items() if _within(sig.latest, now, WEEK_HOURS)}
        order = stories.rank(signals, now, WEEK_HOURS, n=WEEK_STORIES, per_source=WEEK_STORIES)
        rows = self.knowledge.stories(order)
        order = [s for s in order if s in rows]
        leads = self.knowledge.lead_vectors([rows[s].lead_document_id for s in order])
        vectors = {s: leads[rows[s].lead_document_id] for s in order if rows[s].lead_document_id in leads}
        groups, alone = stories.trends(order, vectors, threshold=stories.TREND_SIMILARITY)
        out = Output(command="scan", title="Scan week: what is changing", subject="this week")
        if not groups:
            text = (f"No trends this week: {len(order)} stor{'ies' if len(order) != 1 else 'y'}, none on a shared "
                    "theme." if order else "No stories from your sources in the last 7 days.")
            out.blocks.append(Note(text + " For the top stories: scan", "warning"))
            out.blocks += [Note(p, "warning") for p in report.problems]
            out.suggestions = ["scan", "source list"]
            return out.finalize()
        evidence: list[Evidence] = []
        for group in groups:
            evidence += self.knowledge.lead_evidence([rows[s].lead_document_id for s in group[:TREND_EVIDENCE]])
        numbered = prompts.number_evidence(evidence)
        sid_of = {ne.evidence.document.id: ne.id for ne in numbered}
        clusters = {n: [sid_of[rows[s].lead_document_id] for s in group[:TREND_EVIDENCE]
                        if rows[s].lead_document_id in sid_of] for n, group in enumerate(groups, 1)}
        names = self.knowledge.source_names([d for s in order for d in rows[s].document_ids])
        sources = {n: sorted({name for s in group for d in rows[s].document_ids for name in names.get(d, [])})
                   for n, group in enumerate(groups, 1)}
        task = ("What is changing this week? One entry per cluster of stories, citing only that cluster's "
                "stories:\n" + "\n".join(f"Cluster {n}: {', '.join(ids)}" for n, ids in clusters.items()))
        job = Answering(cache_as="scan.week", key="week", template="scan_week", schema=WeekAnswer,
                        check=lambda a, allowed: _check_week(a, allowed, clusters), task=task,
                        layout=lambda a: _week_layout(a, groups, sources), title=out.title,
                        subject=Subject("this week"), suggestions=["expand > [1]", "scan", 'doc "Weekly AI brief"'])
        out = self.engine.answer(job, Gathered(evidence))
        out.blocks += [Note(p, "warning") for p in report.problems]
        out.blocks.append(Note(f"{len(order)} stories from the last 7 days; {len(groups)} trend"
                               f"{'s' if len(groups) != 1 else ''}; {len(alone)} stor"
                               f"{'ies' if len(alone) != 1 else 'y'} on {'their' if len(alone) != 1 else 'its'} own "
                               "(see them with: scan)."))
        return out

    # -- shared --------------------------------------------------------------------------------------

    def _nothing(self, command: str, label: str, got: Fetched, why: str) -> Output:
        heading = {"whatif": "What if"}.get(command, command.capitalize())
        out = Output(command=command, title=f"{heading}: {label}", subject=label)
        out.blocks.append(Note(f"{why}, so there is nothing to answer from. Answers come only from sources, never "
                               "from the model's memory alone.", "warning"))
        out.blocks += [Note(p, "warning") for p in got.problems]
        out.blocks.append(Note(_activity(got)))
        out.suggestions = [f"search {quote(label)}"]
        return out.finalize()


# -- evidence helpers ---------------------------------------------------------------------------------


def _spread(evidence: list[Evidence], limit: int, per_doc: int) -> list[Evidence]:
    """Drop repeated passages and keep at most `per_doc` per document, so many sources get a say."""
    seen: set[tuple] = set()
    count: dict[object, int] = {}
    out = []
    for e in evidence:
        doc_key = e.document.id if e.document.id >= 0 else e.document.url
        key = (doc_key, e.chunk_id if e.chunk_id >= 0 else e.text)
        if key in seen or count.get(doc_key, 0) >= per_doc:
            continue
        seen.add(key)
        count[doc_key] = count.get(doc_key, 0) + 1
        out.append(e)
    return out[:limit]


def _year(doc: DocumentRow) -> int | None:
    m = _YEAR.match(doc.published_at or "")
    return int(m.group(1)) if m else None


def period_start(period: str) -> int | None:
    m = _YEAR.search(period or "")
    return int(m.group(1)) if m else None


def _within(when: str | None, now: datetime, hours: float) -> bool:
    if not when:
        return True
    try:
        dt = datetime.fromisoformat(when.replace("Z", "+00:00"))
    except ValueError:
        return True
    return (now - dt.astimezone(UTC)).total_seconds() <= hours * 3600


def _cited(text: str) -> set[str]:
    return {f"S{m.group(1)}" for m in CITATION_RE.finditer(text)}


# -- checks -------------------------------------------------------------------------------------------


def _check_expand(a: ExpandAnswer, allowed: set[str]) -> list[str]:
    problems = answer_problems(a.overview, allowed)
    if not 3 <= len(a.sections) <= 6:
        problems.append(f"give 3 to 5 sections, not {len(a.sections)}")
    for s in a.sections:
        problems += [f'section "{s.heading}": {p}' for p in answer_problems(s.text, allowed)]
    if a.open_questions.strip():
        problems += _loose(a.open_questions, allowed, "the open questions")
    cited = _cited(" ".join([a.overview, a.open_questions, *(s.text for s in a.sections)])) & allowed
    need = min(MIN_SOURCES, len(allowed))
    if len(cited) < need:
        problems.append(f"combine the sources: cite at least {need} different ones, not {len(cited)}")
    return problems


def _check_archive(a: ArchiveAnswer, allowed: set[str], years: dict[str, int | None]) -> list[str]:
    problems = answer_problems(a.summary, allowed)
    fewest = min(3, len({y for y in years.values() if y is not None}))  # few dated sources, few milestones
    if not fewest <= len(a.milestones) <= 8:
        problems.append(f"give {max(fewest, 1)} to 8 milestones, not {len(a.milestones)}")
    for m in a.milestones:
        what = f'"{m.concept}"'
        problems += _marked(m.why_it_mattered, allowed, what) + _marked(m.what_came_next, allowed, f"{what} (next)")
        start = period_start(m.period)
        if start is None:
            problems.append(f"{what} needs a period with a year, such as 1997 or 2013–2015")
            continue
        dated = sorted(y for s in _cited(m.why_it_mattered) if (y := years.get(s)) is not None)
        if not dated:
            problems.append(f"{what}: why it mattered must cite a dated source for its period")
        elif not dated[0] - PERIOD_SLACK_Y <= start <= dated[-1] + PERIOD_SLACK_Y:
            problems.append(f"{what}: the period {m.period} does not match the dates of the sources it cites "
                            f"({', '.join(map(str, dated))}); take the period from them")
    return problems


def _check_whatif(a: WhatIfAnswer, allowed: set[str]) -> list[str]:
    problems = answer_problems(a.why, allowed)
    ids = [r.source.strip().strip("[]") for r in a.related]
    problems += [f"{s} is not one of the sources" for s in ids if s not in allowed]
    if len(ids) != len(set(ids)):
        problems.append("name each related source once")
    if len(ids) > 6:
        problems.append("name at most 6 related sources")
    for sid, r in zip(ids, a.related, strict=True):
        problems += _marked(r.relation, allowed, f"related work {sid}")
    if a.status in ("already exists", "exists partially") and not a.related:
        problems.append(f'status "{a.status}" needs the related work that shows it')
    problems += _loose(a.whats_new, allowed, "what's new") + _loose(a.conclusion, allowed, "the conclusion")
    m = ABSOLUTE.search(" ".join([a.why, a.whats_new, a.conclusion]))
    if m:
        problems.append(f'novelty is relative to the sources searched; do not write "{m.group(0)}"')
    return problems


def _check_week(a: WeekAnswer, allowed: set[str], clusters: dict[int, list[str]]) -> list[str]:
    problems = answer_problems(a.overview, allowed)
    got = [t.cluster for t in a.trends]
    if got != list(clusters):
        problems.append(f"give exactly one entry per cluster, in order: {', '.join(map(str, clusters))}")
    for t in a.trends:
        own = set(clusters.get(t.cluster, []))
        problems += [f"cluster {t.cluster}: {p}" for p in answer_problems(t.change, own)]
        if len(t.signals) > 3:
            problems.append(f"cluster {t.cluster}: at most 3 signals")
        for s in t.signals:
            problems += _marked(s, own, f"a signal of cluster {t.cluster}")
    return problems


# -- layouts ------------------------------------------------------------------------------------------


def _expand_layout(a: ExpandAnswer) -> list[Block]:
    blocks: list[Block] = [Paragraph(a.overview)]
    for s in a.sections:
        blocks += [Heading(s.heading, 2), Paragraph(s.text)]
    if a.open_questions.strip():
        blocks.append(Note(f"Open questions: {a.open_questions.strip()}"))
    return blocks


def _whatif_layout(a: WhatIfAnswer, numbered: dict) -> list[Block]:
    items = []
    for r in a.related:
        sid = r.source.strip().strip("[]")
        doc = numbered[sid].evidence.document
        fields = [("source", f"[{sid}]")]
        if doc.published_at:
            fields.append(("published", doc.published_at[:10]))
        items.append(Item(doc.title, body=r.relation, fields=fields))
    related: Block = ItemList(items) if items else Paragraph("Nothing closely related among the sources searched.")
    blocks: list[Block] = [Heading("IDEA", 2), Paragraph(a.idea), Heading("RELATED", 2), related,
                           Heading("STATUS", 2), Paragraph(a.status.capitalize() + "."), Heading("WHY", 2),
                           Paragraph(a.why)]
    if a.whats_new.strip():
        blocks += [Heading("WHAT'S NEW", 2), Paragraph(a.whats_new)]
    return blocks + [Heading("CONCLUSION", 2), Paragraph(a.conclusion)]


def _week_layout(a: WeekAnswer, groups: list[list[int]], sources: dict[int, list[str]]) -> list[Block]:
    items = []
    for t in a.trends:
        body = t.change + ("\n" + "\n".join(f"• {s}" for s in t.signals) if t.signals else "")
        fields = [("stories", str(len(groups[t.cluster - 1])))]
        if sources.get(t.cluster):
            fields.append(("sources", ", ".join(sources[t.cluster][:4])))
        items.append(Item(t.name, body=body, fields=fields))
    return [Paragraph(a.overview), ItemList(items, style="cards")]


# -- activity lines -------------------------------------------------------------------------------------


def _activity(got: Fetched) -> str:
    parts = []
    if got.fetched:
        parts.append("Asked " + ", ".join(f"{PROVIDER_NAMES[p]} ({n})" for p, n in got.fetched.items()))
    reused = [PROVIDER_NAMES[p] for p in PROVIDERS if p in got.reused and p not in got.fetched]
    if reused:
        parts.append("reused today's results from " + ", ".join(reused))
    parts.append(f"{got.created} new paper{'s' if got.created != 1 else ''} stored")
    if got.posts:
        parts.append(f"{got.posts} post{'s' if got.posts != 1 else ''} from your sources")
    if got.web:
        parts.append(f"{got.web} web result{'s' if got.web != 1 else ''} (Tavily)")
    text = "; ".join(parts) + "."
    return text[0].upper() + text[1:]


def _plan_queries(queries: list[str], tried: list[str]) -> list[str]:
    """Planned searches kept: plain words, the right length, new, at most WHATIF_QUERIES."""
    seen = {q.lower() for q in tried}
    kept: list[str] = []
    for raw in queries:
        query = clean_text(re.sub(r'["()\[\]:]', " ", raw))
        if PLAN_WORDS[0] <= len(query.split()) <= PLAN_WORDS[1] and query.lower() not in seen:
            seen.add(query.lower())
            kept.append(query)
    return kept[:WHATIF_QUERIES]


def _searched(got: Fetched, names: list[str]) -> str:
    queries = "; ".join(f'"{q}"' for q in got.queries)
    where = ["arXiv", "Semantic Scholar"]
    if got.posts or names:
        where.append("posts from your sources")
    if got.web:
        where.append("the web (Tavily)")
    concepts = f" Concepts recognised: {', '.join(names)}." if names else ""
    return (f"Searched {', '.join(where)} for {queries}; compared with everything stored.{concepts} Novelty is "
            "judged against these sources only.")

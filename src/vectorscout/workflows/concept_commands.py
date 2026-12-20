"""Concept commands: `isolate`, `learn`, `explain`, `deep`, `working`, `compare`, `ask` (PLAN.md Phase 7).

One engine (docs/API_FLOW.md §6.5):

1. The subject becomes a concept when the dictionary knows it (the cache key is its ID).
2. Evidence, without any AI: the concept's Wikipedia introduction (fetched once and kept) and the stored
   passages that mention it most, from the whole library. Answers are shared by every path, so their
   evidence must not depend on the active path. A subject that is not a known concept uses the active
   path's search instead. `ask` always searches the active path.
3. A cached answer with the same evidence is returned without a call; new evidence refreshes it.
4. One AI call with the command's template and schema; the reply is checked (citations, shape) and
   asked again once if it fails (AIClient).
5. The answer is laid out as the command's output, cited, and cached (not `ask`).

Nothing is answered from the model's memory alone: with no evidence, the command says so and makes no call.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field

from vectorscout.ai import prompts
from vectorscout.ai.answers import (
    AskAnswer,
    CompareAnswer,
    DeepAnswer,
    ExplainAnswer,
    IsolateAnswer,
    LearnAnswer,
    WorkingAnswer,
)
from vectorscout.ai.client import AIClient, AIError, AIUnavailable
from vectorscout.ai.schemas import AnswerSchema
from vectorscout.ai.templates import template_for
from vectorscout.fetch.adapters.base import AdapterError
from vectorscout.fetch.http import FetchError
from vectorscout.fetch.limiter import RateLimited
from vectorscout.fetch.pipeline import FetchPipeline, describe
from vectorscout.guidance.suggestions import quote
from vectorscout.knowledge.api import KnowledgeAPI
from vectorscout.knowledge.dictionary import normalize
from vectorscout.knowledge.retrieval import Evidence
from vectorscout.rendering.citations import CITATION_RE, answer_problems, unknown_citations
from vectorscout.rendering.model import (
    Block,
    Heading,
    Item,
    ItemList,
    Note,
    Output,
    Paragraph,
    Steps,
    Table,
    output_from_dict,
    output_to_dict,
)
from vectorscout.storage.repos import cache as cache_repo
from vectorscout.storage.repos.concepts import ConceptRow
from vectorscout.storage.repos.documents import DocumentRow

EVIDENCE_K = 6  # stored passages per concept, besides its Wikipedia introduction
COMPARE_K = 4  # ... per side in `compare`
ASK_K = 8
LEARNING = {"isolate", "learn", "explain", "deep", "working"}  # mark the concept "learning" in the path
CACHED_NOTE = "Saved answer: no AI call. It refreshes when new sources about this arrive."


class ConceptCommandError(Exception):
    """Shown to the user as the command's error."""


@dataclass
class Subject:
    """What a concept command is about: a known concept, or plain text."""

    text: str
    concept: ConceptRow | None = None

    @property
    def label(self) -> str:
        return self.concept.label if self.concept else self.text

    @property
    def key(self) -> str:
        return self.concept.id if self.concept else "text:" + normalize(self.text)


@dataclass
class Gathered:
    evidence: list[Evidence] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def fingerprint(self) -> str:
        keys = sorted(f"{e.document.id}:{e.chunk_id}" if e.document.id >= 0  # stored passages never change
                      else f"{e.document.url}#{hashlib.sha256(e.text.encode()).hexdigest()[:8]}"
                      for e in self.evidence)
        return hashlib.sha256("|".join(keys).encode()).hexdigest()[:16]


Chooser = Callable[[str, list[str]], str | None]


@dataclass
class Answering:
    """One answer to write: how it is cached, asked, checked and laid out."""

    cache_as: str  # output_cache command: 'learn', 'teach.lesson', ...
    key: str
    template: str
    schema: type[AnswerSchema]
    check: Callable  # (answer, allowed IDs) -> problems
    task: str
    layout: Callable  # answer -> blocks
    title: str
    subject: Subject
    suggestions: list[str] = field(default_factory=list)


class ConceptCommands:
    def __init__(self, knowledge: KnowledgeAPI, fetch: FetchPipeline | None, ai: AIClient | None,
                 graph=None) -> None:
        self.knowledge = knowledge
        self.fetch = fetch
        self.ai = ai
        self.graph = graph  # ConceptGraph, for `compare`'s shared foundations (optional)

    @property
    def conn(self):
        return self.knowledge.db.conn

    # -- subjects ----------------------------------------------------------------------------------

    def subject(self, text: str, concept_id: str | None = None, choose: Chooser | None = None) -> Subject:
        """A drill-down's concept ID, or a typed name resolved without network (plain text if unknown)."""
        if concept_id:
            row = self.knowledge.concepts.get(concept_id)
            if row is not None:
                return Subject(row.label, row)
        text = text.strip().strip('"').strip()
        if not text:
            raise ConceptCommandError("Name a concept, for example: learn \"attention\"")
        res = self.knowledge.resolve_concept(text)
        if res.concept is not None:
            return Subject(text, res.concept)
        if res.candidates:
            options = {f"{c.label} — {c.description or 'no description'}": c for c in res.candidates[:6]}
            picked = choose(f"'{text}' can mean several concepts. Which one?", list(options)) if choose else None
            if picked is None:
                raise ConceptCommandError("cancelled by user")
            return Subject(text, options[picked])
        return Subject(text)

    # -- evidence ------------------------------------------------------------------------------------

    def gather(self, subject: Subject, path_id: int | None, k: int = EVIDENCE_K) -> Gathered:
        out = Gathered()
        if subject.concept is not None:
            intro = self._intro(subject.concept, out)
            if intro is not None:
                out.evidence.append(intro)
            out.evidence += self.knowledge.concept_evidence(subject.concept.id, k)
        elif path_id is not None:
            out.evidence += self.knowledge.retrieve(subject.text, path_id, k=k)
        return out

    def _intro(self, row: ConceptRow, out: Gathered) -> Evidence | None:
        """The concept's Wikipedia introduction: stored after the first fetch (one Wikimedia request)."""
        if not row.wikipedia_url:
            return None
        stored = cache_repo.intro(self.conn, row.id)
        if stored is None:
            if self.fetch is None:
                return None
            title = row.wikipedia_url.rsplit("/", 1)[1].replace("_", " ")
            try:
                text = self.fetch.wikipedia_intro(title)
            except RateLimited as exc:
                out.problems.append(describe("wikipedia", exc))
                return None
            except (FetchError, AdapterError) as exc:
                out.problems.append(describe("wikipedia", exc))
                return None
            stored = cache_repo.Intro(row.id, row.wikipedia_url, title, text.strip())
            cache_repo.save_intro(self.conn, stored)
        if not stored.text:
            return None
        doc = DocumentRow(-1, "encyclopedia", f"{stored.title} (Wikipedia)", stored.url, "Wikipedia", [], None,
                          None, {})
        return Evidence(doc, -1, stored.text, 0.0, True)

    # -- the commands --------------------------------------------------------------------------------

    def run(self, command: str, subject: Subject, path_id: int | None, *, refresh: bool = False) -> Output:
        """isolate, learn, explain, deep, working."""
        out = self.answer(Answering(
            cache_as=command, key=subject.key, template=command, schema=SCHEMAS[command], check=CHECKS[command],
            task=f'{command} "{subject.label}"', layout=LAYOUTS[command],
            title=f"{command.capitalize()}: {subject.label}", subject=subject,
            suggestions=_suggestions(command, subject.label)), self.gather(subject, path_id), refresh=refresh)
        self._mark(command, subject, path_id)
        return out

    def answer(self, job: Answering, gathered: Gathered, *, refresh: bool = False, fingerprint: str | None = None,
               saved_note: bool = True) -> Output:
        """The shared answer step: saved answer for the same evidence, else one checked call (none without
        evidence), laid out, cited and saved. Used by the concept commands and `teach`'s lessons."""
        fingerprint = fingerprint or gathered.fingerprint
        version = template_for(job.template).version
        if not refresh:
            cached = self._cached(job.cache_as, job.key, version, fingerprint, note=saved_note)
            if cached is not None:
                return cached
        if not gathered.evidence:
            return self._nothing(job.cache_as.split(".")[0], job.subject)
        answer, numbered, model = self._ask(job.template, gathered.evidence, job.task, schema=job.schema,
                                            check=job.check)
        out = Output(command=job.cache_as.split(".")[0], title=job.title, subject=job.subject.label)
        out.blocks = job.layout(answer)
        out.sources = _cited_sources(out, numbered)
        out.suggestions = list(job.suggestions)
        cache_repo.put_output(self.conn, job.cache_as, job.key, version, output_to_dict(out), fingerprint, model)
        out.blocks += [Note(p, "warning") for p in gathered.problems]
        return out.finalize()

    def compare(self, left: Subject, right: Subject, path_id: int | None) -> Output:
        a, b = self.gather(left, path_id, COMPARE_K), self.gather(right, path_id, COMPARE_K)
        key = f"{left.key}|{right.key}"
        version = template_for("compare").version
        fingerprint = hashlib.sha256((a.fingerprint + b.fingerprint).encode()).hexdigest()[:16]
        cached = self._cached("compare", key, version, fingerprint)
        if cached is not None:
            return cached
        if not a.evidence or not b.evidence:
            missing = left if not a.evidence else right
            return self._nothing("compare", missing)
        task = f'compare "{left.label}" (A) vs "{right.label}" (B)'
        answer, numbered, model = self._ask("compare", a.evidence + b.evidence, task)
        out = Output(command="compare", title=f"Compare: {left.label} vs {right.label}",
                     subject=f"{left.label} vs {right.label}")
        out.blocks = [Table(["Aspect", left.label, right.label], [[r.aspect, r.a, r.b] for r in answer.rows]),
                      Paragraph(answer.summary)]
        shared = self._shared_foundations(left, right)
        if shared:
            out.blocks.append(ItemList(shared, title="Both build on", style="list"))
        out.sources = _cited_sources(out, numbered)
        out.suggestions = [f"learn {quote(left.label)}", f"learn {quote(right.label)}",
                           f"foundation {quote(left.label)}"]
        cache_repo.put_output(self.conn, "compare", key, version, output_to_dict(out), fingerprint, model)
        out.blocks += [Note(p, "warning") for p in a.problems + b.problems]
        return out.finalize()

    def ask(self, question: str, path_id: int | None) -> Output:
        question = question.strip().strip('"').strip()
        if not question:
            raise ConceptCommandError('Ask a question, for example: ask "why does attention scale quadratically?"')
        if path_id is None:
            raise ConceptCommandError("ask answers from the active path's sources. Create one first: "
                                      "path create <name>")
        evidence = self.knowledge.retrieve(question, path_id, k=ASK_K)
        if not evidence:
            out = Output(command="ask", title=f"Ask: {question}", subject=question)
            out.blocks.append(Note("Nothing in this path covers that yet, so there is no answer to give. Collect "
                                   f"sources first: search {quote(question)}", "warning"))
            out.suggestions = [f"search {quote(question)}"]
            return out.finalize()
        answer, numbered, _ = self._ask("ask", evidence, question)
        out = Output(command="ask", title=f"Ask: {question}", subject=question)
        out.blocks = [Paragraph(answer.answer), *(Paragraph(d) for d in answer.details)]
        if not answer.covered:
            out.blocks.append(Note("The sources only partly answer this. More sources may help: "
                                   f"search {quote(question)}", "warning"))
        out.sources = _cited_sources(out, numbered)
        out.suggestions = [f"search {quote(question)}"] if not answer.covered else []
        return out.finalize()

    # -- helpers -------------------------------------------------------------------------------------

    def _cached(self, command: str, key: str, version: int, fingerprint: str, *, note: bool = True) -> Output | None:
        hit = cache_repo.get_output(self.conn, command, key, version)
        if hit is None or hit.fingerprint != fingerprint:
            return None
        cache_repo.count_hit(self.conn, command, key, version)
        out = output_from_dict(hit.output)
        if note:
            out.blocks.append(Note(CACHED_NOTE))
        return out.finalize()

    def _nothing(self, command: str, subject: Subject) -> Output:
        out = Output(command=command, title=f"{command.capitalize()}: {subject.label}", subject=subject.label)
        why = ("no stored source mentions it and it has no Wikipedia article" if subject.concept is not None
               else "it isn't a known concept and nothing in this path covers it")
        out.blocks.append(Note(f"Nothing to answer from for {subject.label}: {why}. Answers come only from "
                               f"sources, never from the model's memory alone. Collect some first: "
                               f"search {quote(subject.label)}", "warning"))
        out.suggestions = [f"search {quote(subject.label)}"]
        return out.finalize()

    def _ask(self, command: str, evidence: list[Evidence], task: str, *, schema: type[AnswerSchema] | None = None,
             check: Callable | None = None):
        if self.ai is None:
            raise ConceptCommandError(f"`{command}` needs an AI key (set GEMINI_API_KEY in .env).")
        schema = schema or SCHEMAS[command]
        check = check or CHECKS[command]
        allowed = {ne.id for ne in prompts.number_evidence(evidence)}
        try:
            result = self.ai.ask(template_for(command), schema, evidence, task,
                                 check=lambda answer: check(answer, allowed))
        except AIUnavailable as exc:
            raise ConceptCommandError(f"`{command}` needs an AI key. {exc}") from exc
        except AIError as exc:
            raise ConceptCommandError(f"No answer this time: {exc}") from exc
        return result.answer, result.sources, result.model

    def _mark(self, command: str, subject: Subject, path_id: int | None) -> None:
        if command in LEARNING and subject.concept is not None and path_id is not None:
            cache_repo.mark_concept(self.conn, path_id, subject.concept.id, "learning")

    def _shared_foundations(self, left: Subject, right: Subject) -> list[Item]:
        if self.graph is None or left.concept is None or right.concept is None:
            return []
        a = self.graph.relations(left.concept.id)["prerequisites"]
        b = set(self.graph.relations(right.concept.id)["prerequisites"])
        shared = [c for c in a if c in b][:6]
        rows = self.knowledge.concepts.get_many(shared)
        return [Item(rows[c].label, concept_id=c) for c in shared if c in rows]


# -- checks: citations and shape --------------------------------------------------------------------


def _marked(text: str, allowed: set[str], what: str) -> list[str]:
    problems = []
    if not CITATION_RE.search(text):
        problems.append(f"{what} has no citation marker")
    unknown = unknown_citations(text, allowed)
    if unknown:
        problems.append(f"{what} cites {', '.join(unknown)}, which is not in the evidence")
    return problems


def _loose(text: str, allowed: set[str], what: str) -> list[str]:
    """Examples and analogies illustrate rather than state facts: markers optional, but never invented."""
    unknown = unknown_citations(text, allowed)
    return [f"{what} cites {', '.join(unknown)}, which is not in the evidence"] if unknown else []


def _check_isolate(a: IsolateAnswer, allowed: set[str]) -> list[str]:
    problems = answer_problems(a.idea, allowed)
    if not 1 <= len(a.examples) <= 2:
        problems.append("give one or two examples")
    return problems + [p for e in a.examples for p in _loose(e, allowed, "an example")]


def _check_explain(a: ExplainAnswer, allowed: set[str]) -> list[str]:
    return answer_problems(a.explanation, allowed) + _loose(a.analogy, allowed, "the analogy")


def _check_learn(a: LearnAnswer, allowed: set[str]) -> list[str]:
    return [p for text in (a.what_it_is, a.how_it_works, a.where_used) for p in answer_problems(text, allowed)] \
        + _loose(a.example, allowed, "the example")


def _check_deep(a: DeepAnswer, allowed: set[str]) -> list[str]:
    if [lv.stage for lv in a.levels] != ["simple", "intermediate", "advanced"]:
        return ["give exactly three levels in order: simple, intermediate, advanced"]
    problems = [f"the {lv.stage} level needs 2 to 4 sub-ideas" for lv in a.levels if not 1 <= len(lv.ideas) <= 4]
    return problems + [p for lv in a.levels for i in lv.ideas for p in _marked(i.text, allowed, f'"{i.name}"')]


def _check_working(a: WorkingAnswer, allowed: set[str]) -> list[str]:
    if len(a.steps) != 6:
        return [f"give exactly six steps, not {len(a.steps)}"]
    return [p for n, s in enumerate(a.steps, 1) for p in _marked(s, allowed, f"step {n}")]


def _check_compare(a: CompareAnswer, allowed: set[str]) -> list[str]:
    problems = [] if 3 <= len(a.rows) <= 8 else ["give 4 to 7 rows"]
    problems += [p for r in a.rows for p in _marked(f"{r.a} {r.b}", allowed, f'the "{r.aspect}" row')]
    return problems + answer_problems(a.summary, allowed)


def _check_ask(a: AskAnswer, allowed: set[str]) -> list[str]:
    problems = answer_problems(a.answer, allowed)
    return problems + [p for n, d in enumerate(a.details, 1) for p in _marked(d, allowed, f"point {n}")]


SCHEMAS: dict[str, type[AnswerSchema]] = {
    "isolate": IsolateAnswer, "explain": ExplainAnswer, "learn": LearnAnswer, "deep": DeepAnswer,
    "working": WorkingAnswer, "compare": CompareAnswer, "ask": AskAnswer,
}
CHECKS = {
    "isolate": _check_isolate, "explain": _check_explain, "learn": _check_learn, "deep": _check_deep,
    "working": _check_working, "compare": _check_compare, "ask": _check_ask,
}


# -- layouts (PLAN.md §3.5) -------------------------------------------------------------------------


def _isolate(a: IsolateAnswer) -> list[Block]:
    return [Paragraph(a.idea), *(Paragraph(f"Example: {e}") for e in a.examples)]


def _explain(a: ExplainAnswer) -> list[Block]:
    return [Paragraph(a.explanation), Paragraph(f"Think of it like this: {a.analogy}")]


def _learn(a: LearnAnswer) -> list[Block]:
    out: list[Block] = []
    for title, text in (("What it is", a.what_it_is), ("How it works", a.how_it_works), ("Example", a.example),
                        ("Where it is used", a.where_used)):
        out += [Heading(title, 2), Paragraph(text)]
    return out


def _deep(a: DeepAnswer) -> list[Block]:
    out: list[Block] = []
    for level in a.levels:
        out.append(Heading(level.stage.capitalize(), 2))
        out.append(ItemList([Item(i.name, body=i.text) for i in level.ideas], style="list"))
    return out


def _working(a: WorkingAnswer) -> list[Block]:
    return [Steps(a.steps)]


LAYOUTS: dict[str, Callable] = {"isolate": _isolate, "explain": _explain, "learn": _learn, "deep": _deep,
                                "working": _working}


def _cited_sources(out: Output, numbered) -> list:
    """The evidence the answer cites, in citation-ID order (uncited evidence is not listed)."""
    cited = {f"S{m.group(1)}" for text in out.texts() for m in CITATION_RE.finditer(text)}
    seen: dict[str, object] = {}
    for ne in numbered:
        if ne.id in cited and ne.id not in seen:
            seen[ne.id] = ne.source()
    return sorted(seen.values(), key=lambda s: int(s.id[1:]))


def _suggestions(command: str, label: str) -> list[str]:
    q = quote(label)
    return {
        "isolate": [f"learn {q}", f"explain {q}", f"foundation {q}"],
        "explain": [f"learn {q}", f"working {q}", f"jargon {q}"],
        "learn": [f"working {q}", f"jargon {q}", f"teach {q}", f"foundation {q}"],
        "deep": ["explain > [1]", f"working {q}", f"foundation {q}"],
        "working": [f"deep {q}", f"jargon {q}", f"foundation {q}"],
    }[command]

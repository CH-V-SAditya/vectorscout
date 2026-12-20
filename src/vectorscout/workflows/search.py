"""`search "<topic>"`: build up the path's library, then one cited summary (docs/API_FLOW.md §6.2).

1. For each paper provider, reuse an identical search from the last 24 hours
   (no request) or ask the provider once (arXiv and Semantic Scholar in
   parallel, each within its rate limit).
2. Store new papers once (deduplicated), chunk and embed them, and link
   everything found to the active path, with stored posts from followed blogs
   that name the topic (Phase 4). Concepts in them are linked (Phase 3):
   dictionary first, AI only for close calls; a topic the dictionary does
   not know is looked up on Wikidata while the papers are fetched.
3. Retrieve the best evidence from the path (keyword + vector).
4. One small-model call writes a short summary; every sentence must cite a
   retrieved source, or the answer is asked for again once and then dropped.
5. The output lists the papers (addressable [1], [2]…) and ends with Sources;
   the command adds next-step suggestions.

Fetching never blocks the answer: a provider that is down or rate-limited is
reported, and the summary uses whatever the path already holds. Without API
credentials the papers are still collected and listed, without a summary.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from vectorscout.ai import prompts
from vectorscout.ai.answers import SearchSummary
from vectorscout.ai.client import AIClient, AIError, AIUnavailable
from vectorscout.ai.templates import template_for
from vectorscout.fetch.normalize import clean_text
from vectorscout.fetch.pipeline import PROVIDER_NAMES, PROVIDERS, FetchPipeline
from vectorscout.knowledge.api import KnowledgeAPI
from vectorscout.knowledge.retrieval import Evidence
from vectorscout.rendering.citations import answer_problems
from vectorscout.rendering.model import Item, ItemList, Note, Output, Paragraph
from vectorscout.workflows.concepts import ConceptWorkflow, LinkSummary
from vectorscout.workflows.workspace import PathRef

EVIDENCE_K = 10
RESULTS_PER_PROVIDER = 25
MEMO_SECONDS = 24 * 3600


class SearchError(Exception):
    """search cannot run (no topic, no path); the message is shown to the user."""


@dataclass
class SearchReport:
    fetched: dict[str, int] = field(default_factory=dict)  # provider → results returned
    reused: list[str] = field(default_factory=list)  # providers answered from the 24-hour memo
    created: int = 0
    linked: int = 0
    posts: int = 0  # stored blog posts on the topic added to the path (P4)
    problems: list[str] = field(default_factory=list)
    concepts: LinkSummary | None = None
    topic_concept: str | None = None


class SearchWorkflow:
    def __init__(self, knowledge: KnowledgeAPI, fetch: FetchPipeline | None, ai: AIClient | None,
                 concepts: ConceptWorkflow | None = None) -> None:
        self.knowledge = knowledge
        self.fetch = fetch
        self.ai = ai
        self.concepts = concepts
        self.template = template_for("search")

    # -- steps -------------------------------------------------------------------

    def collect(self, topic: str, path: PathRef) -> SearchReport:
        report = SearchReport()
        posts = self.knowledge.posts_about(topic)  # posts from followed blogs that name the topic (P4)
        if posts:
            report.posts = self.knowledge.link_documents(path.id, posts, "search")
            report.linked += report.posts
        to_fetch: list[str] = []
        for provider in PROVIDERS:
            ids = self.knowledge.recent_search(provider, topic, MEMO_SECONDS)
            if ids is None:
                to_fetch.append(provider)
            else:
                report.reused.append(provider)
                report.linked += self.knowledge.link_documents(path.id, ids, "search")
        if not to_fetch:
            return report
        if self.fetch is None:
            report.problems.append("Fetching is unavailable; using papers already stored.")
            return report
        for result in self.fetch.search_papers(topic, limit=RESULTS_PER_PROVIDER, providers=tuple(to_fetch)):
            if result.problem:
                report.problems.append(result.problem)
                continue
            stored = self.knowledge.store_documents(result.documents, path.id, "search")
            self.knowledge.remember_search(result.provider, topic, stored.ids)
            report.fetched[result.provider] = len(result.documents)
            report.created += stored.created
            report.linked += stored.linked
        return report

    def summarize(self, topic: str, evidence: list[Evidence]) -> tuple[SearchSummary | None, str | None]:
        """One AI call. Returns (answer, problem shown instead)."""
        if self.ai is None:
            return None, "Summary skipped: the AI client is not available."
        allowed = {ne.id for ne in prompts.number_evidence(evidence)}

        def check(answer: SearchSummary) -> list[str]:
            return answer_problems(answer.summary, allowed)

        try:
            result = self.ai.ask(self.template, SearchSummary, evidence, f'search on "{topic}"', check=check)
        except AIUnavailable as exc:
            return None, f"Summary skipped. {exc}"
        except AIError as exc:
            return None, f"Summary not shown: {exc}"
        return result.answer, None

    # -- the command ---------------------------------------------------------------

    def run(self, topic: str, path: PathRef | None) -> Output:
        topic = clean_text(topic).strip("\"'")
        if not topic:
            raise SearchError('Give a topic, for example: search "quantization"')
        if path is None:
            raise SearchError("search collects papers into a path. Create one first: path create <name>")

        self.knowledge.warm_up()  # the embedding model loads while the providers answer
        if self.ai is not None:
            self.ai.warm_up()  # so does the AI SDK import
        lookup = self.concepts.start_lookup(topic) if self.concepts is not None else None
        report = self.collect(topic, path)
        if self.concepts is not None:
            report.concepts = self.concepts.link(path_id=path.id)
            concept = self.concepts.topic_concept(topic, lookup, report.concepts)
            report.topic_concept = concept.id if concept else None
            report.problems += report.concepts.problems
        evidence = self.knowledge.retrieve(topic, path.id, k=EVIDENCE_K)
        out = Output(command="search", title=f"Search: {topic}", subject=topic)

        if not evidence:
            out.blocks.append(Note(f'Nothing in this path covers "{topic}" yet.', "warning"))
            out.blocks.extend(Note(p, "warning") for p in report.problems)
            return out

        numbered = prompts.number_evidence(evidence)
        answer, problem = self.summarize(topic, evidence)
        if answer is not None:
            out.blocks.append(Paragraph(answer.summary))
            if answer.gaps.strip():
                out.blocks.append(Note(f"Not covered by these sources: {answer.gaps.strip()}"))
        if problem:
            out.blocks.append(Note(problem, "warning"))

        kinds = {ne.evidence.document.kind for ne in numbered}
        out.blocks.append(ItemList(_items(numbered), title="Papers and posts" if "blog_post" in kinds else "Papers"))
        out.blocks.append(Note(_activity(report, self.knowledge.document_count(path.id))))
        out.blocks.extend(Note(p, "warning") for p in report.problems)
        seen: set[str] = set()
        for ne in numbered:
            if ne.id not in seen:
                seen.add(ne.id)
                out.sources.append(ne.source())
        return out


def _items(numbered: list[prompts.NumberedEvidence]) -> list[Item]:
    items, seen = [], set()
    for ne in numbered:
        doc = ne.evidence.document
        if doc.id in seen:
            continue
        seen.add(doc.id)
        fields = [("source", f"[{ne.id}]")]
        if doc.published_at:
            fields.append(("published", doc.published_at[:10]))
        if doc.authors:
            fields.append(("authors", ", ".join(doc.authors[:3]) + (" et al." if len(doc.authors) > 3 else "")))
        items.append(Item(doc.title, _first_sentence(doc.abstract or ne.evidence.text), fields))
    return items


def _first_sentence(text: str, limit: int = 220) -> str:
    text = " ".join(text.split())
    end = text.find(". ")
    if 0 < end < limit:
        return text[: end + 1]
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def _activity(report: SearchReport, total: int) -> str:
    parts = []
    if report.fetched:
        asked = ", ".join(f"{PROVIDER_NAMES[p]} ({n})" for p, n in report.fetched.items())
        parts.append(f"Asked {asked}")
    if report.reused:
        parts.append("reused today's results from " + ", ".join(PROVIDER_NAMES[p] for p in report.reused))
    parts.append(f"{report.created} new paper{'s' if report.created != 1 else ''} stored")
    if report.posts:
        parts.append(f"{report.posts} post{'s' if report.posts != 1 else ''} from your sources added")
    if report.concepts is not None and report.concepts.concepts:
        n, new = len(report.concepts.concepts), len(report.concepts.new_concepts)
        parts.append(f"{n} concept{'s' if n != 1 else ''} recognised" + (f" ({new} new)" if new else ""))
    parts.append(f"this path now holds {total} document{'s' if total != 1 else ''}")
    text = "; ".join(parts) + "."
    return text[0].upper() + text[1:]


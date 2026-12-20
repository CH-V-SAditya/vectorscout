"""KnowledgeAPI: the single entry point workflows use for stored knowledge (docs/API_FLOW.md §3.2).

Phase 2: documents (store, deduplicate, chunk, embed, link to paths) and
hybrid retrieval. Phase 3: concepts (dictionary, linking, resolution).
Phase 4: feed items (stored keyword-indexed; vectors made on first use),
stories and topic matching. Phase 5: the prerequisite graph (`self.graph`,
knowledge/graph/store.py). Progress joins later.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from vectorscout.fetch.adapters.base import SourceDocument
from vectorscout.fetch.normalize import canonical_url, content_hash, query_key
from vectorscout.knowledge import linking, retrieval, stories
from vectorscout.knowledge.chunking import chunk_text
from vectorscout.knowledge.concepts import ConceptIndex, Resolution, provisional
from vectorscout.knowledge.dictionary import normalize
from vectorscout.knowledge.embeddings import Embedder, EmbeddingUnavailable
from vectorscout.knowledge.graph.store import ConceptGraph
from vectorscout.knowledge.retrieval import Evidence
from vectorscout.storage.db import Database
from vectorscout.storage.repos import app_state
from vectorscout.storage.repos import concepts as concept_repo
from vectorscout.storage.repos import documents as docs_repo
from vectorscout.storage.repos import stories as story_repo
from vectorscout.storage.repos.concepts import ChunkText, ConceptRow, NewConcept, NewMention
from vectorscout.storage.repos.documents import DocumentRow, NewChunk, NewDocument
from vectorscout.storage.repos.stories import FeedDocument, StoryRow, StorySignals

EMBEDDING_MODEL_KEY = "embedding_model"
LINK_BATCH = 2000  # chunks linked per call; older libraries catch up over a few searches
DISAMBIGUATION = "disambiguation"


@dataclass
class LinkReport:
    chunks: int = 0
    mentions: int = 0
    concepts: set[str] = field(default_factory=set)
    new_concepts: list[str] = field(default_factory=list)  # provisional concepts found in these chunks
    close_calls: list[linking.CloseCall] = field(default_factory=list)  # left for the AI


@dataclass
class StoreResult:
    ids: list[int] = field(default_factory=list)  # one per distinct input document, in input order
    created: int = 0
    linked: int = 0
    keyword_only: bool = False  # vectors could not be made; keyword search still works


class KnowledgeAPI:
    def __init__(self, db: Database, embedder: Embedder | None) -> None:
        self.db = db
        self.embedder = embedder
        self.embedding_problem: str | None = None
        self.concepts = ConceptIndex(db)
        self.graph = ConceptGraph(db, self.concepts)

    def warm_up(self) -> None:
        """Start loading the embedding model in the background (overlaps with fetching)."""
        preload = getattr(self.embedder, "preload", None)
        if preload is not None and not getattr(self.embedder, "loaded", True):
            preload()

    # -- documents -----------------------------------------------------------

    def _vectors(self, texts: Sequence[str]) -> list[list[float]] | None:
        if self.embedder is None or not texts:
            return None
        try:
            vectors = self.embedder.embed_passages(texts)
        except EmbeddingUnavailable as exc:
            self.embedding_problem = str(exc)
            return None
        conn = self.db.conn
        if app_state.get(conn, EMBEDDING_MODEL_KEY) is None:
            app_state.put(conn, EMBEDDING_MODEL_KEY, self.embedder.name)
        return vectors

    def store_documents(self, documents: Sequence[SourceDocument], path_id: int | None, added_by: str,
                        source_id: int | None = None, *, embed: bool = True) -> StoreResult:
        """Store each document once (identifier, URL or content hash) and link it to the path.

        `embed=False` (feed polls) stores chunks keyword-indexed only; `ensure_vectors` adds vectors when a
        document is first used. With a source, every document records that the source carried it.
        """
        conn = self.db.conn
        result = StoreResult()
        prepared: list[tuple[NewDocument, list[NewChunk]]] = []
        for doc in documents:
            new = NewDocument(
                kind=doc.kind, title=doc.title, url=canonical_url(doc.url),
                content_hash=content_hash(doc.title, doc.text), publisher=doc.publisher, authors=doc.authors,
                published_at=doc.published_at, abstract=doc.abstract, body_text=doc.body_text,
                image_url=doc.image_url, tags=doc.tags, identifiers=doc.identifiers, source_id=source_id,
            )
            chunks = [NewChunk(c.seq, c.text, c.char_start, c.char_end, c.token_count)
                      for c in chunk_text(doc.lead, doc.title)]
            prepared.append((new, chunks))

        # Embed only what is new (one batch), before the write transaction.
        todo = [(new, chunks) for new, chunks in prepared if docs_repo.find_existing(conn, new) is None]
        texts = [c.text for _, chunks in todo for c in chunks] if embed else []
        vectors = self._vectors(texts)
        if vectors is None and texts:
            result.keyword_only = True
        if vectors is not None:
            it = iter(vectors)
            for _, chunks in todo:
                for c in chunks:
                    c.vector = next(it)

        in_path = docs_repo.path_document_ids(conn, path_id) if path_id is not None else set()
        existing: list[int] = []
        for (new, chunks), doc in zip(prepared, documents, strict=True):
            doc_id, created = docs_repo.store(conn, new, chunks, path_id=path_id, added_by=added_by)
            if source_id is not None:
                docs_repo.add_document_source(conn, doc_id, source_id, doc.upvotes)
            if doc_id not in result.ids:
                result.ids.append(doc_id)
                result.created += int(created)
                if not created:
                    existing.append(doc_id)
            if path_id is not None and doc_id not in in_path:
                in_path.add(doc_id)
                result.linked += 1
        if embed and existing:
            self.ensure_vectors(existing)  # e.g. a feed paper that a search now brings into a path
        return result

    def ensure_vectors(self, document_ids: Sequence[int], *, first_only: bool = False) -> int:
        """Embed the chunks of these documents that have no vector yet (feed items, on first use).

        `first_only`: just each document's opening chunk (enough to group stories, ~20 chunks/s on CPU).
        """
        if self.embedder is None or not document_ids:
            return 0
        missing = docs_repo.chunks_without_vectors(self.db.conn, document_ids, first_only)
        vectors = self._vectors([text for _, text in missing])
        if vectors is None:
            return 0
        docs_repo.save_vectors(self.db.conn, [(cid, v) for (cid, _), v in zip(missing, vectors, strict=True)])
        return len(missing)

    def link_documents(self, path_id: int, ids: Sequence[int], added_by: str) -> int:
        linked = docs_repo.link_many(self.db.conn, path_id, ids, added_by)
        self.ensure_vectors(list(ids))  # retrieval in the path needs them
        return linked

    def documents(self, ids: Sequence[int]) -> dict[int, DocumentRow]:
        return docs_repo.get_many(self.db.conn, ids)

    def image_urls(self, urls: Sequence[str]) -> dict[str, str]:
        """Images published with stored sources, by the source's URL (for `doc`)."""
        return docs_repo.image_urls(self.db.conn, urls)

    def document_count(self, path_id: int) -> int:
        return docs_repo.count_for_path(self.db.conn, path_id)

    def has_chunks(self) -> bool:
        return docs_repo.has_chunks(self.db.conn)

    # -- search memo -------------------------------------------------------------

    def recent_search(self, provider: str, query: str, max_age_s: int = 86_400) -> list[int] | None:
        return docs_repo.recent_search(self.db.conn, provider, query_key(query), max_age_s)

    def remember_search(self, provider: str, query: str, ids: Sequence[int]) -> None:
        docs_repo.save_search(self.db.conn, provider, query_key(query), list(ids))

    # -- retrieval ----------------------------------------------------------------

    def retrieve(self, query: str, path_id: int, k: int = 10) -> list[Evidence]:
        """Hybrid search over the path's documents: keyword and vector, fused, one chunk per document first."""
        conn = self.db.conn
        match = retrieval.fts_query(query)
        keyword = docs_repo.keyword_search(conn, match, path_id, retrieval.CANDIDATES) if match else []
        vector: list = []
        if self.embedder is not None:
            try:
                vector = docs_repo.vector_search(conn, self.embedder.embed_query(query), path_id,
                                                 retrieval.CANDIDATES)
            except EmbeddingUnavailable as exc:
                self.embedding_problem = str(exc)
        chosen = retrieval.diversify(retrieval.fuse(keyword, vector), k)
        rows = docs_repo.get_many(conn, [hit.document_id for hit, _, _ in chosen])
        return [Evidence(rows[hit.document_id], hit.chunk_id, hit.text, score, kw)
                for hit, score, kw in chosen if hit.document_id in rows]

    # -- concepts (P3) ---------------------------------------------------------------

    def resolve_concept(self, name: str, *, fuzzy: bool = True) -> Resolution:
        return self.concepts.resolve(name, fuzzy=fuzzy)

    def link_concepts(self, document_ids: Sequence[int] | None = None, path_id: int | None = None,
                      limit: int = LINK_BATCH) -> LinkReport:
        """Link concepts in chunks not read yet (these documents, or this path's). Close calls are returned."""
        chunks = concept_repo.unlinked_chunks(self.db.conn, document_ids, path_id, limit)
        return self._link(chunks)

    def relink(self, chunks: Sequence[ChunkText]) -> LinkReport:
        return self._link(list(chunks))

    def _link(self, chunks: list[ChunkText]) -> LinkReport:
        report = LinkReport(chunks=len(chunks))
        if not chunks:
            return report
        index = self.concepts
        report.new_concepts = self._new_terms(chunks)
        result = linking.link_chunks(chunks, index.dictionary(), index.get_many, self._similarity)
        mentions = list(result.mentions)
        for call in result.close_calls:
            cached = concept_repo.decision(self.db.conn, DISAMBIGUATION, call.key)
            if cached is None:
                report.close_calls.append(call)
            elif cached.get("concept"):
                mentions.append(NewMention(call.chunk.id, cached["concept"], call.surface, call.char_start, "ai",
                                           linking.CONFIDENCE["ai"]))
        report.mentions = concept_repo.save_mentions(self.db.conn, result.chunk_ids, mentions)
        report.concepts = {m.concept_id for m in mentions}
        concept_repo.delete_unbacked_provisional(self.db.conn)
        return report

    def _new_terms(self, chunks: list[ChunkText]) -> list[str]:
        """Provisional concepts for "Long Form (LF)" definitions the dictionary does not know.

        A known long form with a new acronym gains the acronym as an alias instead.
        """
        dictionary = self.concepts.dictionary()
        new: list[NewConcept] = []
        for d in linking.acronym_definitions(chunks):
            norm = normalize(d.long_form)
            known = next((dictionary.by_norm[f] for f in (norm, linking.singular(norm)) if f in dictionary), None)
            if known:
                ids = {e.concept_id for e in known}
                if len(ids) == 1 and normalize(d.acronym) not in dictionary:
                    self.concepts.add_aliases(ids.pop(), [(d.acronym, "extracted")])
                continue
            new.append(provisional(d.long_form, "acronym", [(d.long_form, "extracted"), (d.acronym, "extracted")]))
        if new:
            self.concepts.add(new)
        return [c.id for c in new]

    def _similarity(self, chunk: ChunkText, candidates: Sequence[ConceptRow]) -> dict[str, float] | None:
        """Cosine between the passage and each candidate's "label: description"; None without vectors."""
        if self.embedder is None:
            return None
        conn = self.db.conn
        chunk_vec = concept_repo.chunk_vectors(conn, [chunk.id]).get(chunk.id)
        if chunk_vec is None:
            return None
        ids = [c.id for c in candidates]
        model = self.embedder.name
        vectors = concept_repo.concept_vectors(conn, ids, model)
        missing = [c for c in candidates if c.id not in vectors]
        if missing:
            try:
                made = self.embedder.embed_passages([f"{c.label}: {c.description or c.label}" for c in missing])
            except EmbeddingUnavailable as exc:
                self.embedding_problem = str(exc)
                return None
            fresh = {c.id: v for c, v in zip(missing, made, strict=True)}
            concept_repo.save_concept_vectors(conn, fresh, model)
            vectors.update(fresh)
        return {cid: linking.cosine(chunk_vec, vec) for cid, vec in vectors.items()}

    def apply_decisions(self, calls: Sequence[linking.CloseCall], choices: dict[str, str | None], model: str) -> int:
        """Store the AI's choice for each close call (remembered for good) and link the chosen concepts."""
        conn = self.db.conn
        concept_repo.save_decisions(conn, DISAMBIGUATION, {k: {"concept": v} for k, v in choices.items()}, model)
        mentions = [NewMention(c.chunk.id, choices[c.key], c.surface, c.char_start, "ai", linking.CONFIDENCE["ai"])
                    for c in calls if choices.get(c.key)]
        return concept_repo.save_mentions(conn, [], mentions, replace=False)

    def add_concept(self, concept: NewConcept) -> tuple[ConceptRow | None, LinkReport]:
        """Add a concept, merge provisional ones with the same name into it, and find it in stored chunks."""
        self.concepts.add([concept])
        row = self.concepts.get(concept.id)
        if row is None:
            return None, LinkReport()
        if row.status == "canonical":
            self.concepts.merge_provisional_into(row)
        report = self.backfill(row.id)
        concept_repo.delete_unbacked_provisional(self.db.conn)
        return self.concepts.get(concept.id), report

    def backfill(self, concept_id: str) -> LinkReport:
        """Link again the stored chunks that contain one of the concept's names (keyword index, no scan)."""
        chunks: dict[int, ChunkText] = {}
        for alias in self.concepts.aliases(concept_id):
            words = normalize(alias).split()
            if not words or (len(words) == 1 and len(words[0]) < 3):
                continue
            phrase = '"' + " ".join(words) + '"'
            for chunk in concept_repo.chunks_matching(self.db.conn, phrase):
                chunks[chunk.id] = chunk
        return self._link(list(chunks.values())) if chunks else LinkReport()

    def concept_lookup_cached(self, name: str, max_miss_age_s: int) -> tuple[bool, str | None]:
        return concept_repo.lookup(self.db.conn, normalize(name), max_miss_age_s)

    def remember_lookup(self, name: str, concept_id: str | None) -> None:
        concept_repo.save_lookup(self.db.conn, normalize(name), concept_id)

    def known_concepts(self, ids: Iterable[str]) -> set[str]:
        return set(self.concepts.get_many(ids))

    def concepts_in(self, document_ids: Sequence[int], n: int = 8) -> list[tuple[ConceptRow, int]]:
        """The concepts these documents mention most widely: (concept, number of documents)."""
        counted = concept_repo.concepts_in_documents(self.db.conn, list(document_ids))
        rows = self.concepts.get_many(cid for cid, _ in counted[: n * 2])
        return [(rows[cid], k) for cid, k in counted if cid in rows][:n]

    def documents_mentioning(self, concept_id: str) -> list[int]:
        return concept_repo.documents_of(self.db.conn, concept_id)

    def concept_evidence(self, concept_id: str, k: int) -> list[Evidence]:
        """The stored passages that mention a concept most, one per document, from the whole library (Phase 7:
        concept answers are shared by every path, so their evidence must not depend on the active path)."""
        conn = self.db.conn
        found = concept_repo.chunks_mentioning(conn, concept_id, k)
        rows = docs_repo.get_many(conn, [d for d, _, _ in found])
        return [Evidence(rows[d], chunk, text, 0.0, True) for d, chunk, text in found if d in rows]

    # -- feeds and stories (P4) ----------------------------------------------------------

    def store_feed_items(self, items: Sequence[tuple[int, SourceDocument]]) -> dict[int, StoreResult]:
        """Store polled items per source, keyword-indexed only (vectors come on first use)."""
        by_source: dict[int, list[SourceDocument]] = {}
        for source_id, doc in items:
            by_source.setdefault(source_id, []).append(doc)
        return {sid: self.store_documents(docs, None, "feed", sid, embed=False) for sid, docs in by_source.items()}

    def build_stories(self, since: str, *, ids: Sequence[int] | None = None,
                      include_list_only: bool = False, history_since: str | None = None) -> list[int]:
        """Group recent documents without a story into stories; returns the new story IDs.

        Only the documents being grouped (and the recent stories' leads) are embedded.
        """
        conn = self.db.conn
        docs = story_repo.unassigned_documents(conn, since, include_list_only=include_list_only, ids=ids)
        if not docs:
            return []
        recent = story_repo.recent_stories(conn, history_since or since)  # to merge with, or to build on
        self.ensure_vectors([d.id for d in docs] + [s.lead_document_id for s in recent], first_only=True)
        vectors = docs_repo.lead_vectors(conn, [d.id for d in docs] + [s.lead_document_id for s in recent])
        existing = [(s.id, s.title, vectors.get(s.lead_document_id)) for s in recent]
        grouping = stories.group(docs, {d.id: vectors[d.id] for d in docs if d.id in vectors}, existing)
        for story_id, joined in grouping.joins.items():
            story_repo.add_documents(conn, story_id, [d.id for d in joined])
        created = []
        for new in grouping.new:
            lead = new.lead
            created.append(story_repo.create(conn, lead.title, lead.id, [d.id for d in new.documents], new.follows))
        return created

    def stories(self, ids: Sequence[int]) -> dict[int, StoryRow]:
        return story_repo.get_many(self.db.conn, ids)

    def recent_story_ids(self, since: str) -> list[int]:
        return [s.id for s in story_repo.recent_stories(self.db.conn, since)]

    def story_signals(self, ids: Sequence[int]) -> dict[int, StorySignals]:
        return story_repo.signals(self.db.conn, ids)

    def stories_of(self, document_ids: Sequence[int]) -> dict[int, int]:
        return story_repo.stories_of_documents(self.db.conn, document_ids)

    def source_names(self, document_ids: Sequence[int]) -> dict[int, list[str]]:
        return story_repo.source_names(self.db.conn, document_ids)

    def save_story_summaries(self, rows: Sequence[tuple[int, dict, str, str, str]]) -> None:
        story_repo.save_summaries(self.db.conn, rows)

    def mark_stories_shown(self, ids: Sequence[int]) -> None:
        story_repo.mark_shown(self.db.conn, ids)

    def lead_evidence(self, document_ids: Sequence[int]) -> list[Evidence]:
        """Each document's opening chunk as evidence (title, date and source come with the document)."""
        conn = self.db.conn
        rows = docs_repo.get_many(conn, document_ids)
        chunks = docs_repo.first_chunks(conn, list(rows))
        return [Evidence(rows[d], chunks[d][0], chunks[d][1], 0.0, True) for d in document_ids
                if d in rows and d in chunks]

    def topic_names(self, topic: str) -> list[str]:
        """The topic and, if it names a known concept, that concept's other names (for matching)."""
        res = self.resolve_concept(topic)
        names = [topic]
        if res.found:
            names += [res.concept.label] + self.concepts.aliases(res.concept.id)
        return list(dict.fromkeys(n for n in names if n.strip()))[:25]

    def documents_about(self, topic: str, since: str, limit: int = 60) -> list[int]:
        """Recent followed-source documents that name the topic (or one of its names), best match first."""
        match = retrieval.phrase_query(self.topic_names(topic))
        if not match:
            return []
        hits = docs_repo.keyword_search(self.db.conn, match, None, 400)
        order = list(dict.fromkeys(h.document_id for h in hits))
        recent = set(docs_repo.recent_feed_documents(self.db.conn, order, since))
        return [d for d in order if d in recent][:limit]

    def posts_about(self, topic: str, limit: int = 10) -> list[int]:
        """Stored blog posts that name the topic, for `search` to add to a path."""
        match = retrieval.phrase_query(self.topic_names(topic))
        if not match:
            return []
        hits = docs_repo.keyword_search(self.db.conn, match, None, 200)
        order = list(dict.fromkeys(h.document_id for h in hits))
        return docs_repo.of_kind(self.db.conn, order, "blog_post")[:limit]

    def prune_feed_papers(self, days: int = 30) -> int:
        removed = docs_repo.prune_unused_feed_papers(self.db.conn, days)
        if removed:
            concept_repo.delete_unbacked_provisional(self.db.conn)
        return removed


__all__ = ["FeedDocument", "KnowledgeAPI", "LinkReport", "StoreResult"]

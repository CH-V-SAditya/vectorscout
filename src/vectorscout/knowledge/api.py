"""KnowledgeAPI: the single entry point workflows use for stored knowledge (docs/API_FLOW.md §3.2).

Phase 2: documents (store, deduplicate, chunk, embed, link to paths) and
hybrid retrieval. Concepts (P3), the graph (P5) and progress join later.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from vectorscout.fetch.adapters.base import SourceDocument
from vectorscout.fetch.normalize import canonical_url, content_hash, query_key
from vectorscout.knowledge import retrieval
from vectorscout.knowledge.chunking import chunk_text
from vectorscout.knowledge.embeddings import Embedder, EmbeddingUnavailable
from vectorscout.knowledge.retrieval import Evidence
from vectorscout.storage.db import Database
from vectorscout.storage.repos import app_state
from vectorscout.storage.repos import documents as docs_repo
from vectorscout.storage.repos.documents import DocumentRow, NewChunk, NewDocument

EMBEDDING_MODEL_KEY = "embedding_model"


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
                        source_id: int | None = None) -> StoreResult:
        """Store each document once (identifier, URL or content hash) and link it to the path."""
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
                      for c in chunk_text(doc.text, doc.title)]
            prepared.append((new, chunks))

        # Embed only what is new (one batch), before the write transaction.
        todo = [(new, chunks) for new, chunks in prepared if docs_repo.find_existing(conn, new) is None]
        texts = [c.text for _, chunks in todo for c in chunks]
        vectors = self._vectors(texts)
        if vectors is None and texts:
            result.keyword_only = True
        if vectors is not None:
            it = iter(vectors)
            for _, chunks in todo:
                for c in chunks:
                    c.vector = next(it)

        in_path = docs_repo.path_document_ids(conn, path_id) if path_id is not None else set()
        for new, chunks in prepared:
            doc_id, created = docs_repo.store(conn, new, chunks, path_id=path_id, added_by=added_by)
            if doc_id not in result.ids:
                result.ids.append(doc_id)
                result.created += int(created)
            if path_id is not None and doc_id not in in_path:
                in_path.add(doc_id)
                result.linked += 1
        return result

    def link_documents(self, path_id: int, ids: Sequence[int], added_by: str) -> int:
        return docs_repo.link_many(self.db.conn, path_id, ids, added_by)

    def documents(self, ids: Sequence[int]) -> dict[int, DocumentRow]:
        return docs_repo.get_many(self.db.conn, ids)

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

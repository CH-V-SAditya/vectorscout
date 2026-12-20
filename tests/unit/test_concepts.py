"""Phase 3 unit tests: concept linking on hand-labelled tricky cases (PLAN.md Phase 3).

Uses the bundled starter dictionary (Wikidata IDs below are from it):
Q17084460 convolutional neural network, Q5058375 cellular neural network (both "CNN"),
Q103701642 attention, Q121362277 retrieval-augmented generation ("RAG"), Q798503 backpropagation.
"""

from __future__ import annotations

import pytest

from vectorscout.fetch.adapters.base import SourceDocument
from vectorscout.knowledge.api import KnowledgeAPI
from vectorscout.knowledge.concepts import ConceptIndex, provisional
from vectorscout.knowledge.dictionary import Dictionary, is_exact_case, normalize
from vectorscout.knowledge.linking import acronym_definitions, singular
from vectorscout.storage.db import Database
from vectorscout.storage.repos import paths
from vectorscout.storage.repos.concepts import AliasRow, ChunkText

from conftest import HashingEmbedder

CONV, CELL, ATTENTION, RAG, BACKPROP = "Q17084460", "Q5058375", "Q103701642", "Q121362277", "Q798503"


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "v.db")
    yield database
    database.close()


@pytest.fixture
def kb(db):
    return KnowledgeAPI(db, HashingEmbedder())


def paper(n: int, title: str, abstract: str) -> SourceDocument:
    return SourceDocument(kind="paper", title=title, url=f"https://arxiv.org/abs/2401.{n:05d}", publisher="arXiv",
                          abstract=abstract, identifiers=[("arxiv", f"2401.{n:05d}")])


def store(db, kb, *docs: SourceDocument) -> list[int]:
    pid = paths.create(db.conn, f"p{len(docs)}-{docs[0].title[:5]}").id
    return kb.store_documents(list(docs), pid, "search").ids


def mentions(db, doc_id: int) -> dict[str, str]:
    rows = db.conn.execute("SELECT m.concept_id, m.surface, m.method FROM mentions m "
                           "JOIN chunks c ON c.id = m.chunk_id WHERE c.document_id = ?", (doc_id,)).fetchall()
    return {r[0]: r[2] for r in rows}


def scan(text: str, aliases: list[tuple[str, str]]) -> list[tuple[str, list[str]]]:
    d = Dictionary([AliasRow(normalize(a), a, cid, "label") for a, cid in aliases], 1)
    return [(h.surface, h.concept_ids) for h in d.scan(text)]


# -- matching ---------------------------------------------------------------------------


def test_names_match_whole_words_and_acronyms_keep_their_case():
    aliases = [("CNN", "Q1"), ("attention", "Q2"), ("neural network", "Q3"), ("neural network pruning", "Q4")]
    text = "A CNN with attention, not cnn.com, CNNs or attentional; neural network pruning helps."
    assert scan(text, aliases) == [("CNN", ["Q1"]), ("attention", ["Q2"]), ("CNNs", ["Q1"]),
                                   ("neural network pruning", ["Q4"])], "longest match wins; plural acronym ok"


def test_normalization_ignores_hyphens_case_and_accents():
    assert normalize("Retrieval-Augmented  Generation") == "retrieval augmented generation"
    assert normalize("Naïve Bayes") == "naive bayes"
    assert scan("We use retrieval augmented-generation here.", [("Retrieval-augmented generation", "Q9")]) == [
        ("retrieval augmented-generation", ["Q9"])]
    assert is_exact_case("LoRA") and is_exact_case("GPT-4") and not is_exact_case("Transformer")
    assert singular("large language models") == "large language model"


def test_generic_words_and_tiny_lowercase_names_are_never_linked():
    assert scan("Accuracy and loss improved; we ai it.", [("accuracy", "Q1"), ("loss", "Q2"), ("ai", "Q3")]) == []


# -- linking on stored papers ---------------------------------------------------------


def test_rag_and_its_long_form_link_to_one_concept(db, kb):
    [doc] = store(db, kb, paper(1, "Better RAG", "Retrieval-augmented generation (RAG) grounds a large language "
                                                "model in retrieved documents. RAG reduces hallucination."))
    kb.link_concepts([doc])
    found = mentions(db, doc)
    assert found[RAG] == "dictionary"
    assert "Q115305900" in found, "large language model"


def test_a_misspelling_from_wikipedia_redirects_still_links(db, kb):
    [doc] = store(db, kb, paper(2, "Training nets", "Backpropogation through a convolutional neural network with "
                                                    "stochastic gradient descent."))
    kb.link_concepts([doc])
    assert BACKPROP in mentions(db, doc)


def test_an_ordinary_word_links_only_in_an_ai_passage(db, kb):
    ai, plain = store(db, kb,
                      paper(3, "Transformers", "Self-attention in a transformer: attention weighs tokens before "
                                               "the large language model predicts the next one."),
                      paper(4, "Weather notes", "Pay attention to the forecast; dropout of rain gauges was common."))
    kb.link_concepts([ai, plain])
    assert ATTENTION in mentions(db, ai)
    assert mentions(db, plain) == {}, "no AI context: 'attention' and 'dropout' are ordinary words here"


def test_same_name_different_meanings_is_settled_by_context(db, kb):
    images, circuits = store(db, kb,
                             paper(5, "Image features", "A CNN learns features by filter and kernel optimization "
                                                        "in a feed-forward neural network for images."),
                             paper(6, "Analog arrays", "A CNN is a parallel computing paradigm where communication "
                                                       "is allowed between neighbouring units only, like a neural "
                                                       "network of cells."))
    report = kb.link_concepts([images, circuits])
    assert mentions(db, images).get(CONV) == "context"
    assert mentions(db, circuits).get(CELL) == "context"
    assert report.close_calls == []


def test_a_close_call_is_left_for_the_ai_and_its_answer_is_remembered(db, kb, monkeypatch):
    [doc] = store(db, kb, paper(7, "Networks", "We compare a CNN with a recurrent neural network."))
    monkeypatch.setattr(kb, "_similarity", lambda chunk, cands: {c.id: 0.5 for c in cands})  # a dead heat
    report = kb.link_concepts([doc])
    assert [c.surface for c in report.close_calls] == ["CNN"]
    call = report.close_calls[0]
    assert {c.id for c in call.candidates} == {CONV, CELL}
    kb.apply_decisions([call], {call.key: CONV}, "test-model")
    assert mentions(db, doc)[CONV] == "ai"

    db.conn.execute("UPDATE chunks SET linked_at = NULL")
    again = kb.link_concepts([doc])
    assert again.close_calls == [], "the decision is reused, never asked twice"
    assert mentions(db, doc)[CONV] == "ai"


def test_a_new_acronym_definition_becomes_a_provisional_concept_backed_by_its_paper(db, kb):
    [doc] = store(db, kb, paper(8, "Depth routing", "We introduce Mixture of Depths (MoD), which routes tokens. "
                                                    "MoD saves compute in a transformer."))
    report = kb.link_concepts([doc])
    assert report.new_concepts == ["vs:mixture-of-depths"]
    concept = kb.concepts.get("vs:mixture-of-depths")
    assert concept.status == "provisional" and concept.label == "Mixture of Depths"
    assert kb.documents_mentioning(concept.id) == [doc], "provisional concepts are backed by their sources"


def test_concepts_are_shared_by_every_path(db, kb):
    first = paths.create(db.conn, "routing").id
    second = paths.create(db.conn, "efficiency").id
    [a] = kb.store_documents([paper(20, "Depth routing", "We introduce Mixture of Depths (MoD), which routes "
                                                          "tokens.")], first, "search").ids
    [b] = kb.store_documents([paper(21, "Cheaper inference", "Mixture of Depths cuts compute in a transformer.")],
                             second, "search").ids
    assert kb.link_concepts(path_id=first).new_concepts == ["vs:mixture-of-depths"]
    assert kb.link_concepts(path_id=second).new_concepts == [], "the second path reuses the concept"
    assert db.conn.execute("SELECT COUNT(*) FROM concepts WHERE label = 'Mixture of Depths'").fetchone()[0] == 1
    assert sorted(kb.documents_mentioning("vs:mixture-of-depths")) == sorted([a, b])


def test_a_known_long_form_gains_a_new_acronym_instead(db, kb):
    [doc] = store(db, kb, paper(9, "Deep nets", "The vanishing gradient problem (VGP) slows backpropagation in a "
                                                "deep artificial neural network."))
    report = kb.link_concepts([doc])
    assert report.new_concepts == []
    vgp = kb.concepts.resolve("vanishing gradient problem").concept
    assert "VGP" in kb.concepts.aliases(vgp.id)


def test_acronym_definitions_need_matching_initials():
    chunks = [ChunkText(1, 1, "t", "Low-Rank Adaptation (LoRA) and Direct Preference Optimization (DPO) and "
                                   "the result (Table 2) and a model (GPT) and Mixture of Experts (MoEs).")]
    found = {(d.long_form, d.acronym) for d in acronym_definitions(chunks)}
    assert found == {("Low-Rank Adaptation", "LoRA"), ("Direct Preference Optimization", "DPO"),
                     ("Mixture of Experts", "MoE")}


def test_documents_stored_before_phase_3_are_linked_later(db, kb):
    [doc] = store(db, kb, paper(10, "Old", "A convolutional neural network trained with backpropagation."))
    assert db.conn.execute("SELECT count(*) FROM chunks WHERE linked_at IS NULL").fetchone()[0] == 1
    kb.link_concepts(path_id=None)
    assert db.conn.execute("SELECT count(*) FROM chunks WHERE linked_at IS NULL").fetchone()[0] == 0
    assert CONV in mentions(db, doc)


# -- resolving names typed by the user ---------------------------------------------------


def test_names_resolve_exactly_by_acronym_by_plural_and_with_typos(db):
    index = ConceptIndex(db)
    assert index.resolve("RAG").concept.id == RAG
    assert index.resolve("rag").concept.id == RAG, "typed names are not case-sensitive"
    assert index.resolve("convolutional neural networks").concept.id == CONV
    typo = index.resolve("retreival augmented generation")
    assert typo.concept.id == RAG and typo.method == "fuzzy"
    assert index.resolve("zzzz unknown topic").concept is None


def test_an_ambiguous_name_returns_every_candidate(db):
    res = ConceptIndex(db).resolve("CNN")
    assert res.method == "ambiguous" and {c.id for c in res.candidates} == {CONV, CELL}


def test_the_seed_is_loaded_once(db):
    index = ConceptIndex(db)
    n = index.count()
    assert n > 500
    ConceptIndex(db).ensure_seed()
    assert ConceptIndex(db).count() == n


def test_a_known_concept_absorbs_a_provisional_one_with_the_same_name(db, kb):
    [doc] = store(db, kb, paper(11, "Routing", "Sparse Spline Routing Networks (SSRNs) replace weights with "
                                               "splines in a neural network trained by backpropagation."))
    kb.link_concepts([doc])
    assert kb.concepts.get("vs:sparse-spline-routing-networks").status == "provisional"
    from vectorscout.storage.repos.concepts import NewConcept

    row, _ = kb.add_concept(NewConcept("Q999999999", "sparse spline routing network", "neural network architecture",
                                       "canonical", "lookup", wikidata_url="https://www.wikidata.org/wiki/Q999999999",
                                       aliases=[("Sparse Spline Routing Networks", "sparse spline routing networks",
                                                 "wikidata_alias")]))
    assert row.id == "Q999999999"
    assert kb.concepts.get("vs:sparse-spline-routing-networks").id == "Q999999999", "merged: follows the pointer"
    assert "Q999999999" in mentions(db, doc)
    assert db.conn.execute("SELECT status FROM concepts WHERE id = 'vs:sparse-spline-routing-networks'"
                           ).fetchone()[0] == "merged"


def test_provisional_helper_builds_a_local_id():
    c = provisional("Speculative Cascades", "topic", [("Speculative Cascades", "user")])
    assert c.id == "vs:speculative-cascades" and c.status == "provisional"

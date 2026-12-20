"""Phase 2 citation contract (PLAN.md §7) for `search` and stored papers."""

from __future__ import annotations

import pytest

from vectorscout.fetch.adapters import arxiv, semantic_scholar
from vectorscout.rendering.citations import answer_problems, citation_problems, sentences, uncited_sentences
from vectorscout.rendering.model import ItemList, Paragraph


@pytest.fixture
def searched(search_shell):
    shell, buffer = search_shell()
    shell.handle("path create quant")
    out = shell.handle('search "quantization"').steps[0].output
    return shell, out, buffer


def test_every_summary_sentence_is_cited_and_every_citation_is_listed(searched):
    _, out, _ = searched
    summary = next(b for b in out.blocks if isinstance(b, Paragraph)).text
    assert uncited_sentences(summary) == []
    assert citation_problems(out) == []
    listed = {s.id for s in out.sources}
    assert answer_problems(summary, listed) == []


def test_every_paper_shown_has_an_id_a_url_and_a_source_entry(searched):
    shell, out, _ = searched
    items = next(b for b in out.blocks if isinstance(b, ItemList)).items
    sources = {s.id: s for s in out.sources}
    for item in items:
        sid = dict(item.fields)["source"].strip("[]")
        src = sources[sid]
        assert src.title == item.label and src.url and src.kind == "paper"
    conn = shell.db.conn
    for row in conn.execute("SELECT id, url FROM documents"):
        schemes = {r[0] for r in conn.execute("SELECT scheme FROM document_identifiers WHERE document_id = ?",
                                              (row["id"],))}
        assert schemes & {"arxiv", "doi"}, f"document {row['url']} has no arXiv ID or DOI"


def test_arxiv_papers_link_to_abstract_pages_never_pdfs(searched):
    shell, out, buffer = searched
    for src in out.sources:
        if "arxiv" in src.url:
            assert src.url.startswith("https://arxiv.org/abs/") and "v" not in src.url.rsplit(".", 1)[-1]
    assert "/pdf/" not in buffer.getvalue()
    for (url,) in shell.db.conn.execute("SELECT url FROM documents"):
        assert "/pdf/" not in url


def test_adapters_drop_papers_that_could_not_be_cited():
    from conftest import recording

    for doc in semantic_scholar.parse_search(recording("s2_search_sample.json")):
        assert doc.identifier("arxiv") or doc.identifier("doi")
    for doc in arxiv.parse_api(recording("arxiv_search_quantization.xml")):
        assert doc.url.startswith("https://arxiv.org/abs/")


@pytest.mark.parametrize("text, uncited", [
    ("Models are compressed [S1]. Rounding errors matter [S2].", 0),
    ("As shown by Gao et al. in 2024, errors compound [S1].", 0),
    ("Methods (e.g. GPTQ) reduce bits [S1]. This one has none.", 1),
    ("Claim one. [S1] Claim two [S2].", 0),  # a marker after the period counts for the next sentence's span
    ("No citations at all.", 1),
])
def test_sentence_checks(text, uncited):
    assert len(uncited_sentences(text)) == uncited, sentences(text)


def test_unknown_citation_is_a_problem():
    assert answer_problems("A claim [S4].", {"S1", "S2"})[0].startswith("cites S4")

"""Citation contract for `scan` and `focus` (PLAN.md §7, Phase 4): every item has its URL, source and date,
and no item is shown without a stored document."""

from __future__ import annotations

from vectorscout.fetch.normalize import canonical_url
from vectorscout.rendering.model import ItemList


def shown(out):
    lists = [b for b in out.blocks if isinstance(b, ItemList)]
    return lists[0].items if lists else []


def test_every_scan_item_has_its_url_source_and_date(scan_shell):
    shell, _, _ = scan_shell()
    out = shell.handle("scan").steps[0].output
    items = shown(out)
    assert items and len(items) == len(out.sources)
    for item, src in zip(items, out.sources, strict=True):
        fields = dict(item.fields)
        assert src.url.startswith("https://") and src.title and src.publisher
        assert src.date and len(src.date) == 10 and fields["date"] == src.date
        assert fields["source"].startswith(f"[{src.id}] ") and len(fields["source"]) > len(src.id) + 3


def test_no_item_without_a_stored_document(scan_shell):
    shell, _, _ = scan_shell()
    out = shell.handle("scan").steps[0].output
    stored = {canonical_url(r[0]) for r in shell.db.conn.execute("SELECT url FROM documents")}
    assert out.sources and all(canonical_url(s.url) in stored for s in out.sources)
    for (story_id, lead) in shell.db.conn.execute("SELECT id, lead_document_id FROM stories"):
        assert shell.db.conn.execute("SELECT 1 FROM story_documents WHERE story_id = ? AND document_id = ?",
                                     (story_id, lead)).fetchone(), "a story's lead is one of its documents"


def test_arxiv_items_link_to_abstract_pages(scan_shell):
    shell, _, _ = scan_shell()
    out = shell.handle("scan").steps[0].output
    papers = [s for s in out.sources if "arxiv.org" in s.url]
    assert papers and all(s.url.startswith("https://arxiv.org/abs/") for s in papers)


def test_focus_items_follow_the_same_contract(scan_shell):
    shell, _, _ = scan_shell()
    out = shell.handle('focus "mixture of experts"').steps[0].output
    stored = {canonical_url(r[0]) for r in shell.db.conn.execute("SELECT url FROM documents")}
    assert out.sources and all(s.date and canonical_url(s.url) in stored for s in out.sources)

import pytest

from vectorscout.rendering.citations import cited_ids
from vectorscout.rendering.model import InvalidReference, Item, ItemList, Output, Paragraph, Source, combine
from vectorscout.syntax import parse_address

from conftest import sample_output


def test_numbering_nests_and_continues_across_lists():
    out = sample_output().finalize()
    out.blocks.append(ItemList(items=[Item("Extra")]))
    out.finalize()
    assert out.addresses == ["[1]", "[1.1]", "[1.2]", "[2]", "[2.1]", "[3]", "[4]"]


def test_resolve_single_range_and_all():
    out = sample_output().finalize()
    assert [i.label for i in out.resolve(parse_address("[1.2]"))] == ["Training data"]
    assert [i.label for i in out.resolve(parse_address("[1-2]"))] == ["Language models", "Embeddings"]
    assert len(out.resolve(parse_address("[*]"))) == 3


@pytest.mark.parametrize("ref", ["[9]", "[1.9]", "[2-5]"])
def test_invalid_reference(ref):
    with pytest.raises(InvalidReference):
        sample_output().finalize().resolve(parse_address(ref))


def test_output_without_items_has_no_references():
    with pytest.raises(InvalidReference):
        Output(command="x").finalize().resolve(parse_address("[1]"))


def test_combine_renumbers_sources_and_markers():
    a = Output(command="explain", title="A", blocks=[Paragraph("about A [S1]")],
               sources=[Source("S1", "Paper A", "https://a.example")])
    b = Output(command="explain", title="B", blocks=[Paragraph("about B [S1] and A [S2]")],
               sources=[Source("S1", "Paper B", "https://b.example"), Source("S2", "Paper A", "https://a.example")])
    merged = combine("explain", [a, b])
    assert [(s.id, s.url) for s in merged.sources] == [("S1", "https://a.example"), ("S2", "https://b.example")]
    texts = [blk.text for blk in merged.blocks if isinstance(blk, Paragraph)]
    assert texts == ["about A [S1]", "about B [S2] and A [S1]"]
    assert cited_ids(merged) == {"S1", "S2"}

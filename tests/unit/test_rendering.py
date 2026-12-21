import pytest

from vectorscout.rendering.citations import CitationError
from vectorscout.rendering.model import Heading, Item, ItemList, Note, Output, Paragraph, Source, Steps, Table
from vectorscout.rendering.render import Renderer, to_plain

from conftest import make_console, sample_output


def test_plain_render_of_every_block_type():
    out = Output(command="x", title="Title", subject="s")
    out.blocks += [
        Heading("Section", level=2),
        Paragraph("Body text."),
        Note("Careful", tone="warning"),
        ItemList(items=[Item("Alpha", "first", fields=[("Why", "because")], children=[Item("Beta")])]),
        Steps(["start", "finish"]),
        Table(columns=["A", "B"], rows=[["1", "2"]]),
    ]
    text = to_plain(out.finalize())
    for expected in ["Title", "Section", "Body text.", "Warning: Careful", "[1] Alpha: first",
                     "    Why: because", "  [1.1] Beta", "[STEP 1] start", "[STEP 2] finish", "A  B", "1  2"]:
        assert expected in text, expected


def test_plain_table_without_headers_has_no_blank_header_line():
    out = Output(command="x", blocks=[Table(columns=["", ""], rows=[["Syntax", "learn <concept>"]])])
    assert to_plain(out).splitlines()[0] == "Syntax  learn <concept>"


def test_plain_mode_has_no_ansi_codes():
    console, buffer = make_console(terminal=False)
    Renderer(console).render(sample_output().finalize())
    assert "\x1b[" not in buffer.getvalue()


def test_rich_mode_renders_tree_cards_and_footer():
    console, buffer = make_console(terminal=True)
    renderer = Renderer(console)
    assert not renderer.plain
    out = sample_output()
    out.blocks.append(ItemList(style="cards", items=[Item("News item", fields=[("Source", "MarkTechPost")])]))
    renderer.render(out.finalize())
    text = buffer.getvalue()
    for expected in ["[1] Language models", "[1.2] Training data", "[4] News item", "Source: MarkTechPost",
                     "Sources", "[S1] Retrieval-Augmented Generation", "Next:"]:
        assert expected in text, expected


def test_render_refuses_broken_citations():
    console, buffer = make_console()
    out = Output(command="ask", blocks=[Paragraph("Claim [S2].")])
    with pytest.raises(CitationError):
        Renderer(console).render(out)
    assert buffer.getvalue() == ""


def test_a_publisher_already_in_the_title_is_not_repeated():
    out = Output(command="learn", title="t", blocks=[Paragraph("A claim [S1]. Another [S2].")],
                 sources=[Source("S1", "Attention (Wikipedia)", "https://en.wikipedia.org/wiki/A", "Wikipedia"),
                          Source("S2", "A paper", "https://arxiv.org/abs/1", "arXiv", "2024-01-02")])
    text = to_plain(out)
    assert "Attention (Wikipedia) https://" in text and "(Wikipedia) (Wikipedia)" not in text
    assert "A paper (arXiv, 2024-01-02)" in text


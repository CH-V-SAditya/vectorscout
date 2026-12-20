"""Citation contract (PLAN.md §7) at the Phase 0 level: footer and marker checks."""

from vectorscout.rendering.citations import citation_problems, cited_ids
from vectorscout.rendering.model import Item, ItemList, Output, Paragraph, Source, Steps, Table
from vectorscout.rendering.render import to_plain

from conftest import sample_output


def test_sources_footer_always_appears_when_an_output_cites():
    text = to_plain(sample_output().finalize())
    assert "Sources" in text
    assert "[S1] Retrieval-Augmented Generation (arXiv, 2020-05-22) https://arxiv.org/abs/2005.11401" in text


def test_no_footer_without_sources():
    assert "Sources" not in to_plain(Output(command="x", blocks=[Paragraph("plain")]))


def test_markers_are_found_in_every_kind_of_block():
    out = Output(command="x", blocks=[
        Paragraph("a [S1]"),
        ItemList(items=[Item("b [S2]", "c [S3]", fields=[("k", "d [S4]")], children=[Item("e [S5]")])]),
        Steps(["f [S6]"]),
        Table(columns=["c"], rows=[["g [S7]"]]),
    ])
    assert cited_ids(out) == {f"S{i}" for i in range(1, 8)}


def test_cited_but_unlisted_source_is_a_problem():
    out = Output(command="x", blocks=[Paragraph("a [S1] b [S2]")],
                 sources=[Source("S1", "t", "https://x.example")])
    assert citation_problems(out) == ["[S2] is cited but not listed in Sources."]


def test_source_without_url_is_a_problem():
    out = Output(command="x", sources=[Source("S1", "t", "")])
    assert citation_problems(out) == ["[S1] has no URL."]


def test_concept_addresses_are_not_mistaken_for_citations():
    out = Output(command="x", blocks=[Paragraph("see [1.2] and [3]")])
    assert cited_ids(out) == set() and citation_problems(out) == []


def test_uncited_output_is_withheld_by_the_executor(shell_factory):
    shell, out, _ = shell_factory()
    result = shell.handle('ask "anything"')
    assert result.steps[0].status == "withheld"
    assert "Output withheld: [S9] is cited but not listed in Sources." in out.getvalue()
    assert "An unsupported claim" not in out.getvalue()

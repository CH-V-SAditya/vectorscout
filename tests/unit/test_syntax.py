import pytest

from vectorscout.syntax import Op, ParseError, parse_address, parse_entry_ref, parse_line, tokenize


def names(line):
    return [[s.name for s in g.steps] for g in line.groups]


def test_empty_line():
    assert parse_line("   ").is_empty


@pytest.mark.parametrize("text", ['learn "RAG"', "LEARN RAG", "learn: RAG", "Learn:RAG", "learn RAG"])
def test_case_colon_and_optional_quotes(text):
    line = parse_line(text)
    step = line.first_step
    assert step.name == "learn"
    assert step.text == "RAG"


def test_quoted_text_keeps_spaces_and_operators():
    step = parse_line('ask "is a > b; and c && d?"').first_step
    assert step.text == "is a > b; and c && d?"


def test_apostrophes_are_plain_characters():
    tokens = tokenize("what's new in agents")
    assert [t.text for t in tokens] == ["what's", "new", "in", "agents"]


def test_typographic_quotes():
    assert parse_line("learn \u201cmixture of experts\u201d").first_step.text == "mixture of experts"


def test_refine_chain_binds_references():
    line = parse_line("deep > [2] > isolate > [2.1]")
    assert names(line) == [["deep", "isolate"]]
    deep, isolate = line.groups[0].steps
    assert deep.target.start == (2,)
    assert isolate.target.start == (2, 1)


def test_groups_and_connectors():
    line = parse_line('search "q" && foundation "q" ; scan')
    assert names(line) == [["search"], ["foundation"], ["scan"]]
    assert line.connectors == [Op.AND, Op.THEN]


def test_inline_reference_is_target():
    step = parse_line('jargon "RAG" > explain [*]').groups[0].steps[1]
    assert step.target.all and step.args == []


def test_range_reference():
    addr = parse_line("learn [1-3]").first_step.target
    assert addr.start == (1,) and addr.end == (3,) and addr.is_multi


def test_compare_args():
    step = parse_line('compare "LoRA" vs "QLoRA"').first_step
    assert [t.text for t in step.args] == ["LoRA", "vs", "QLoRA"]


@pytest.mark.parametrize(
    "text, fragment",
    [
        ('learn "RAG', "Unclosed quote"),
        ("learn RAG &&", "Missing command"),
        ("&& learn RAG", "Missing command"),
        ("learn RAG > > deep", "Missing command"),
        ("[2]", "needs a command"),
        ('learn "RAG" > [1]', "already has a subject"),
        ("learn [0]", "starts at 1"),
        ("learn [3-1]", "range"),
        ("learn [1.1-2.3]", "range"),
        ("learn [x]", "not a valid reference"),
        ("learn RAG [1]", "on its own"),
        ('"learn" RAG', "command name comes first"),
    ],
)
def test_bad_input(text, fragment):
    with pytest.raises(ParseError, match=fragment):
        parse_line(text)


def test_address_parsing():
    assert parse_address("[*]").all
    assert parse_address("[1.2.3]").start == (1, 2, 3)
    assert parse_address("[2.1-2.4]").end == (2, 4)
    assert parse_address("not") is None


def test_entry_refs():
    ref = parse_entry_ref("#3-#7")
    assert (ref.start, ref.end) == (3, 7)
    assert parse_entry_ref("#4").end == 4
    with pytest.raises(ParseError):
        parse_entry_ref("#7-#3")


def test_entry_refs_stay_as_args():
    step = parse_line('doc #3-#7 "Embeddings"').first_step
    assert [t.text for t in step.args] == ["#3-#7", "Embeddings"]

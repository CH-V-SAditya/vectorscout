import pytest

from vectorscout.commands.catalog import build_registry
from vectorscout.guidance.patterns import match_plain_english
from vectorscout.guidance.suggestions import is_valid_line, valid_suggestions
from vectorscout.shell.completion import VectorScoutCompleter, current_segment, syntax_hint

from conftest import with_planned

REGISTRY = build_registry()
PLANNED = with_planned(build_registry())


@pytest.mark.parametrize(
    "text, expected",
    [
        ("what do I need to know before learning RAG?", 'foundation "RAG"'),
        ("prerequisites for transformers", 'foundation "transformers"'),
        ("what is RAG?", 'learn "RAG"'),
        ("What's a transformer", 'learn "transformer"'),
        ("how does attention work?", 'working "attention"'),
        ("how do diffusion models work", 'working "diffusion models"'),
        ("LoRA vs QLoRA", 'compare "LoRA" vs "QLoRA"'),
        ("difference between CNNs and RNNs", 'compare "CNNs" vs "RNNs"'),
        ("explain backpropagation simply", 'explain "backpropagation"'),
        ("eli5 embeddings", 'explain "embeddings"'),
        ("teach me RAG", 'teach "RAG"'),
        ("what's new in agents?", 'focus "agents"'),
        ("latest news on quantization", 'focus "quantization"'),
        ("what's new", "scan"),
        ("what's changing this week", "scan week"),
        ("key concepts in computer vision", 'core "computer vision"'),
        ("jargon of RAG", 'jargon "RAG"'),
        ("history of NLP", 'archive "NLP"'),
        ("tell me everything about mixture of experts", 'expand "mixture of experts"'),
        ("has anyone built RAG with a prerequisite graph?", 'whatif "RAG with a prerequisite graph"'),
        ("find papers on speculative decoding", 'search "speculative decoding"'),
        ("go deeper into attention", 'deep "attention"'),
    ],
)
def test_plain_english_patterns(text, expected):
    assert match_plain_english(text) == expected


@pytest.mark.parametrize("text", ["the weather is nice", "", "   "])
def test_no_match(text):
    assert match_plain_english(text) is None


def test_every_pattern_result_is_a_valid_command():
    samples = ["what is RAG", "how does RAG work", "a vs b", "teach me x", "what's new in y", "scan"]
    for text in samples:
        line = match_plain_english(text)
        if line:
            assert is_valid_line(line, REGISTRY, require_available=False), line


def test_plain_english_is_proposed_not_run(shell_factory, calls):
    shell, out, ui = shell_factory()
    shell.handle("what do I need to know before learning RAG?")
    assert ui.proposals == ['foundation "RAG"']
    assert calls.log == []
    assert '→ foundation "RAG"' in out.getvalue()


def test_accepted_proposal_runs(shell_factory, calls):
    shell, _, _ = shell_factory(run_proposals=True)
    shell.handle("what do I need to know before learning RAG?")
    assert calls.log == [("foundation", "RAG")]


def test_english_starting_with_a_command_word_is_translated(shell_factory, calls):
    shell, _, ui = shell_factory()
    shell.handle("teach me transformers")
    assert ui.proposals == ['teach "transformers"'] and calls.log == []


def test_bare_command_still_runs_directly(shell_factory, calls):
    shell, _, ui = shell_factory()
    shell.handle("learn attention")
    assert ui.proposals == [] and calls.log == [("learn", "attention")]


def test_typo_gets_suggestions(shell_factory):
    shell, out, _ = shell_factory()
    shell.handle("serach rag")
    assert "Unknown command 'serach'. Did you mean: search" in out.getvalue()


def test_unmatched_english_points_to_help(shell_factory):
    shell, out, _ = shell_factory()
    shell.handle("the weather is nice today")
    assert "Type help" in out.getvalue()


def test_valid_suggestions_filters_and_limits():
    assert valid_suggestions(["help", "roadmap status", "nonsense", "help examples", "help teach", "exit"],
                             PLANNED) == ["help", "help examples", "help teach"]


def test_current_segment_ignores_operators_in_quotes():
    assert current_segment('ask "a > b" > lea') == " lea"
    assert current_segment("scan && foc") == " foc"


def test_completion_commands_subcommands_and_references(shell_factory):
    shell, _, _ = shell_factory()
    completer = VectorScoutCompleter(shell.registry, shell.state, providers={"path": lambda: ["quantization"]})
    assert completer.candidates("fo") == ["focus", "foundation"]
    assert completer.candidates('learn "x" > ex') == ["exit", "explain", "expand"]
    assert completer.candidates("path cr") == ["create"]
    assert completer.candidates("help comb") == ["combinators"]
    assert completer.candidates("switch qu") == ["quantization"]
    shell.handle('foundation "RAG"')
    assert completer.candidates("learn [1") == ["[1]", "[1.1]", "[1.2]"]


def test_syntax_hint():
    assert syntax_hint("compare a", REGISTRY).startswith("compare <A> vs <B>")
    assert "planned" not in syntax_hint("compare a", REGISTRY), "built in Phase 7"
    assert "planned, Phase 12" in syntax_hint("roadmap s", PLANNED)
    assert "planned" not in syntax_hint("key s", REGISTRY), "built in Phase 11"
    assert syntax_hint("", REGISTRY) is None
    assert syntax_hint("zzz", REGISTRY) is None

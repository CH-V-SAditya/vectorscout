import pytest

from vectorscout.ai.templates import TEMPLATES
from vectorscout.commands.catalog import GROUP_ORDER, build_registry
from vectorscout.commands.examples import COMBINATORS, EXAMPLE_GROUPS, TOP_EXAMPLES
from vectorscout.commands.registry import Cost
from vectorscout.guidance.suggestions import is_valid_line
from vectorscout.rendering.render import to_plain

REGISTRY = build_registry()
ALL_EXAMPLE_LINES = sorted(
    {line for spec in REGISTRY for line, _ in spec.examples}
    | {line for _, rows in EXAMPLE_GROUPS for line, _ in rows}
    | {line for line, _ in TOP_EXAMPLES}
    | {example for _, _, example in COMBINATORS}
)

PLAN_COMMANDS = {
    "help", "exit", "path", "switch", "session", "note", "pin", "recall", "scan", "focus", "search",
    "source", "foundation", "core", "jargon", "isolate", "learn", "explain", "deep", "working",
    "compare", "ask", "teach", "expand", "archive", "whatif", "doc",
    "continue", "skip", "stop",  # teach's controls (PLAN.md §3.4: "the user types continue, skip or stop")
    "key",  # PLAN.md Phase 11: API keys set from the app
}
TEMPLATE_OF = {"continue": "teach", "skip": "teach"}  # a course's next lesson is written by `teach`


def test_registry_covers_every_planned_command():
    assert set(REGISTRY.names) == PLAN_COMMANDS
    assert "chat" not in REGISTRY


@pytest.mark.parametrize("spec", list(REGISTRY), ids=lambda s: s.name)
def test_every_command_is_documented(spec):
    assert spec.summary and spec.syntax and spec.accepts
    assert spec.group in GROUP_ORDER
    assert spec.examples, "every command needs at least one example"


@pytest.mark.parametrize("spec", [s for s in REGISTRY if s.cost.uses_ai], ids=lambda s: s.name)
def test_ai_commands_have_a_combinator_example_and_a_style_template(spec):
    if spec.name not in TEMPLATE_OF:  # course controls take no subject, so nothing chains into them
        assert any(any(op in line for op in (">", "&&", ";")) for line, _ in spec.examples)
    assert TEMPLATE_OF.get(spec.name, spec.name) in TEMPLATES


@pytest.mark.parametrize("line", ALL_EXAMPLE_LINES)
def test_every_example_parses_and_binds(line):
    assert is_valid_line(line, REGISTRY, require_available=False), line


BUILT_THROUGH_PHASE = 11


def test_exactly_the_finished_phases_are_built():
    """A command is runnable if and only if its phase is finished."""
    for spec in REGISTRY:
        assert spec.available == (spec.phase <= BUILT_THROUGH_PHASE), spec.name


def test_aliases():
    assert REGISTRY.get("quit").name == "exit"
    assert REGISTRY.get("LEARN").name == "learn"


def test_help_overview_lists_groups_combinators_and_examples(shell_factory):
    shell, out, _ = shell_factory(fake=False, planned=True)
    shell.handle("help")
    text = out.getvalue()
    for group in GROUP_ORDER:
        assert group in text
    assert "Combinators" in text and "Useful combinations" in text
    assert "Phase 12" in text and "ready" in text


def test_help_command_page(shell_factory):
    shell, out, _ = shell_factory(fake=False)
    shell.handle("help compare")
    text = out.getvalue()
    assert "compare <A> vs <B>" in text and "planned for" not in text and "Examples" in text
    shell.handle("help key")
    assert "key set <name>" in out.getvalue() and "planned for" not in out.getvalue()


def test_help_topics(shell_factory):
    shell, out, _ = shell_factory(fake=False)
    shell.handle("help combinators ; help examples")
    text = out.getvalue()
    assert "Failsafe" in text and "Sessions and documents" in text


def test_help_unknown_topic_suggests(shell_factory):
    shell, out, _ = shell_factory(fake=False)
    result = shell.handle("help serach")
    assert "Did you mean: search" in out.getvalue()
    assert result.status == "failed"


def test_cost_values_are_readable():
    assert Cost.FREE.value == "free" and not Cost.FREE.uses_ai


def test_help_output_has_no_numbered_items():
    from vectorscout.commands.help import _overview

    out = _overview(REGISTRY).finalize()
    assert out.addresses == []
    assert "Basics" in to_plain(out)

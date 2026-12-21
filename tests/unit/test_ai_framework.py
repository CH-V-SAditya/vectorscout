import pytest
from pydantic import Field

from vectorscout.ai.schemas import AnswerSchema, ReplyError, parse_reply
from vectorscout.ai.templates import COMMON_RULES, TEMPLATES


class WorkingAnswer(AnswerSchema):
    steps: list[str] = Field(min_length=6, max_length=6)


GOOD = '{"steps": ["a", "b", "c", "d", "e", "f"]}'


def test_parse_reply_accepts_fenced_json():
    assert parse_reply(WorkingAnswer, f"```json\n{GOOD}\n```").steps[0] == "a"


@pytest.mark.parametrize("bad", ["not json", '{"steps": ["a"]}', '{"steps": [], "extra": 1}'])
def test_parse_reply_rejects_bad_replies(bad):
    with pytest.raises(ReplyError):
        parse_reply(WorkingAnswer, bad)


def test_templates_carry_common_rules_and_limits():
    for template in TEMPLATES.values():
        text = template.system_text()
        rules = COMMON_RULES if template.evidence_rules else COMMON_RULES[-1:]
        assert all(rule in text for rule in rules)
        assert 0 < template.max_output_tokens <= 1500
        assert template.tier in ("small", "mid")


def test_only_answers_from_knowledge_skip_the_evidence_rules():
    # `translate` turns a request into a command line and `plan` an idea into searches: no evidence, no facts
    assert [t.command for t in TEMPLATES.values() if not t.evidence_rules] == ["links", "plan", "translate"]
    assert "numbered evidence" not in TEMPLATES["links"].system_text()
    assert "numbered evidence" in TEMPLATES["links_sourced"].system_text()


def test_template_tiers_match_plan():
    assert TEMPLATES["working"].tier == "mid" and "six" in " ".join(TEMPLATES["working"].rules)
    assert TEMPLATES["isolate"].tier == "small"
    assert TEMPLATES["translate"].tier == "small"


def test_grouped_citation_markers_become_one_marker_per_source():
    """Gemini wrote "[S1, S5]" in a live `expand` (2026-12-21); the checks and renderer expect "[S1][S5]"."""
    from vectorscout.rendering.citations import split_grouped

    assert split_grouped("a [S1, S5].") == "a [S1][S5]."
    assert split_grouped("b [S2–S4] and [S1; S3 and S7]") == "b [S2][S3][S4] and [S1][S3][S7]"
    assert split_grouped("[S9-S2] stays two ends; [S1][S2] unchanged") == "[S9][S2] stays two ends; [S1][S2] unchanged"


def test_an_answer_with_grouped_markers_passes_the_citation_check(tmp_path):
    from types import SimpleNamespace

    from vectorscout.ai.answers import SearchSummary
    from vectorscout.ai.client import AIClient
    from vectorscout.config import Settings
    from vectorscout.rendering.citations import answer_problems

    from conftest import FakeClaude

    fake = FakeClaude([{"summary": "Weights use fewer bits [S1, S2]. Rounding errors are compensated [S2].",
                        "gaps": ""}])
    client = AIClient(Settings(home=tmp_path, ai_provider="claude", anthropic_api_key="k"), create=fake)
    doc = SimpleNamespace(id=1, url="u1", title="t", publisher="p", published_at=None, kind="paper")
    doc2 = SimpleNamespace(id=2, url="u2", title="t2", publisher="p", published_at=None, kind="paper")
    from vectorscout.ai.templates import template_for
    from vectorscout.knowledge.retrieval import Evidence

    ev = [Evidence(doc, 1, "a", 0.0), Evidence(doc2, 2, "b", 0.0)]
    result = client.ask(template_for("search"), SearchSummary, ev, "t",
                        check=lambda a: answer_problems(a.summary, {"S1", "S2"}))
    assert result.answer.summary.startswith("Weights use fewer bits [S1][S2].") and len(fake.calls) == 1

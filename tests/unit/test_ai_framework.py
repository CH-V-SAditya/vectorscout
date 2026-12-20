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
    # `translate` turns a request into a command line: it has no evidence and states no facts
    assert [t.command for t in TEMPLATES.values() if not t.evidence_rules] == ["links", "translate"]
    assert "numbered evidence" not in TEMPLATES["links"].system_text()
    assert "numbered evidence" in TEMPLATES["links_sourced"].system_text()


def test_template_tiers_match_plan():
    assert TEMPLATES["working"].tier == "mid" and "six" in " ".join(TEMPLATES["working"].rules)
    assert TEMPLATES["isolate"].tier == "small"
    assert TEMPLATES["translate"].tier == "small"

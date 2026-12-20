"""Free plain-English → command translation (no AI).

Common phrasings map to commands with regular expressions. The result is
always shown to the user for confirmation before it runs. Anything these
patterns do not cover goes to the AI translator (Phase 7).

Order matters: more specific patterns come first ("what's new in X" before
"what is X").
"""

from __future__ import annotations

import re
from collections.abc import Callable

from vectorscout.guidance.suggestions import quote

_FILLER = r"(?:an?\s+|the\s+)?"
_X = r"(?P<x>.+?)"
_END = r"\s*[?.!]*$"


def _q(name: str) -> Callable[[re.Match[str]], str]:
    return lambda m: f"{name} {quote(_clean(m.group('x')))}"


def _compare(m: re.Match[str]) -> str:
    return f"compare {quote(_clean(m.group('a')))} vs {quote(_clean(m.group('b')))}"


def _clean(text: str) -> str:
    text = text.strip().strip("\"'\u201c\u201d")
    text = re.sub(r"\s+(?:please|for me|simply|in simple terms|in detail)$", "", text, flags=re.I)
    return text.strip()


_RULES: list[tuple[str, Callable[[re.Match[str]], str]]] = [
    # keeping up
    (rf"^(?:what'?s|what is|what has been)\s+new\s+(?:in|with|on|about)\s+{_X}{_END}", _q("focus")),
    (rf"^(?:any\s+)?(?:latest|recent)\s+(?:news|updates|developments)\s+(?:in|on|about)\s+{_X}{_END}", _q("focus")),
    (rf"^(?:any\s+)?updates?\s+(?:in|on|about)\s+{_X}{_END}", _q("focus")),
    (rf"^(?:what'?s new|what is new|latest (?:ai )?news|any news|what happened (?:in ai )?today){_END}",
     lambda m: "scan"),
    (rf"^what(?:'s| is)\s+changing(?:\s+in ai)?(?:\s+this week)?{_END}", lambda m: "scan week"),
    # mapping
    (
        r"^what (?:do|should) i (?:need to )?(?:know|learn|understand) (?:first )?before "
        rf"(?:learning |studying )?{_X}{_END}",
        _q("foundation"),
    ),
    (rf"^(?:prerequisites|foundations)\s+(?:for|of)\s+{_X}{_END}", _q("foundation")),
    (rf"^(?:key|core|main)\s+(?:concepts|ideas)\s+(?:in|of)\s+{_X}{_END}", _q("core")),
    (rf"^(?:terms|jargon|vocabulary|terminology)\s+(?:in|of|for|related to|used in)\s+{_X}{_END}", _q("jargon")),
    (rf"^(?:history of|how did)\s+{_X}(?:\s+evolve)?{_END}", _q("archive")),
    # teaching and concepts
    (rf"^(?:teach me|i want to learn|help me learn)\s+(?:about\s+)?{_X}{_END}", _q("teach")),
    (rf"^(?:explain|describe)\s+{_X}\s+(?:simply|like i'?m (?:five|5)|in simple terms|for a beginner){_END}",
     _q("explain")),
    (rf"^eli5\s+{_X}{_END}", _q("explain")),
    (rf"^how (?:does|do|is|are)\s+{_FILLER}{_X}\s+(?:work|works|done|implemented){_END}", _q("working")),
    (rf"^(?:go deeper|deep dive)\s+(?:into|on)\s+{_X}{_END}", _q("deep")),
    (rf"^(?:technical details|internals)\s+of\s+{_X}{_END}", _q("deep")),
    (rf"^(?:difference|differences)\s+between\s+(?P<a>.+?)\s+and\s+(?P<b>.+?){_END}", _compare),
    (rf"^compare\s+(?P<a>.+?)\s+(?:and|with|to)\s+(?P<b>.+?){_END}", _compare),
    (rf"^(?:compare\s+)?(?P<a>[^?]+?)\s+(?:vs\.?|versus)\s+(?P<b>.+?){_END}", _compare),
    (rf"^(?:tell me )?everything about\s+{_X}{_END}", _q("expand")),
    (rf"^(?:has anyone|did anyone)\s+(?:built|done|tried|made)\s+{_X}{_END}", _q("whatif")),
    (rf"^(?:is|would)\s+{_X}\s+(?:be\s+)?(?:a\s+)?(?:novel|new)(?:\s+idea)?{_END}", _q("whatif")),
    (rf"^(?:find|get)\s+(?:papers|research|articles)\s+(?:on|about)\s+{_X}{_END}", _q("search")),
    (rf"^search\s+for\s+{_X}{_END}", _q("search")),
    (rf"^(?:what(?:'s| is| are)|define|meaning of)\s+{_FILLER}{_X}{_END}", _q("learn")),
]

_COMPILED = [(re.compile(pattern, re.IGNORECASE), build) for pattern, build in _RULES]


def match_plain_english(text: str) -> str | None:
    """Return a command line for a plain-English request, or None."""
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return None
    for pattern, build in _COMPILED:
        m = pattern.match(cleaned)
        if m:
            line = build(m)
            if '""' not in line:
                return line
    return None

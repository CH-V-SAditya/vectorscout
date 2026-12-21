"""Citation contract checks (PLAN.md section 7).

An output that cites must list every source it cites. A marker such as [S3]
that points to no listed source is a contract violation, and the output is
withheld instead of being shown as is.
"""

from __future__ import annotations

import re

from vectorscout.rendering.model import Output

CITATION_RE = re.compile(r"\[S(\d+)\]")
# "[S1, S5]", "[S1; S5]", "[S2-S4]", "[S2–S4]": grouped markers some models write (Gemini, measured 2026-12-21)
_GROUPED = re.compile(r"\[\s*S\d+(?:\s*(?:[,;]|[-–—]|,?\s*and)\s*S\d+)+\s*\]")
_PART = re.compile(r"S(\d+)(?:\s*[-–—]\s*S(\d+))?")
MAX_RANGE = 20


def split_grouped(text: str) -> str:
    """Grouped citation markers as one marker per source: "[S1, S5]" → "[S1][S5]", "[S2–S4]" → "[S2][S3][S4]"."""

    def one(m: re.Match) -> str:
        ids: list[int] = []
        for part in _PART.finditer(m.group(0)):
            start = int(part.group(1))
            end = int(part.group(2)) if part.group(2) else start
            span = range(start, end + 1) if 0 <= end - start <= MAX_RANGE else (start, end)  # odd ranges: both ends
            ids += [n for n in span if n not in ids]
        return "".join(f"[S{n}]" for n in ids)

    return _GROUPED.sub(one, text)


class CitationError(ValueError):
    """The output breaks the citation contract."""


def cited_ids(output: Output) -> set[str]:
    return {f"S{m.group(1)}" for text in output.texts() for m in CITATION_RE.finditer(text)}


def citation_problems(output: Output) -> list[str]:
    problems: list[str] = []
    listed = {src.id for src in output.sources}
    for missing in sorted(cited_ids(output) - listed, key=lambda s: int(s[1:])):
        problems.append(f"[{missing}] is cited but not listed in Sources.")
    for src in output.sources:
        if not src.url:
            problems.append(f"[{src.id}] has no URL.")
    return problems


def check_citations(output: Output) -> None:
    problems = citation_problems(output)
    if problems:
        raise CitationError(" ".join(problems))


# -- sentence-level checks for AI answers (PLAN.md §7) -------------------------

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")
_ABBREV = re.compile(r"\b(?:e\.g|i\.e|et al|vs|cf|Fig|Eq|approx)\.$", re.IGNORECASE)


def sentences(text: str) -> list[str]:
    """Split prose into sentences, keeping common abbreviations (e.g., et al.) inside their sentence."""
    parts: list[str] = []
    for piece in _SENTENCE_END.split(text.strip()):
        if parts and _ABBREV.search(parts[-1]):
            parts[-1] = f"{parts[-1]} {piece}"
        elif piece.strip():
            parts.append(piece.strip())
    return parts


def uncited_sentences(text: str) -> list[str]:
    return [s for s in sentences(text) if not CITATION_RE.search(s)]


def unknown_citations(text: str, allowed: set[str]) -> list[str]:
    found = {f"S{m.group(1)}" for m in CITATION_RE.finditer(text)}
    return sorted(found - allowed, key=lambda s: int(s[1:]))


def answer_problems(text: str, allowed: set[str]) -> list[str]:
    """Why an AI paragraph breaks the citation contract; empty if it is acceptable."""
    problems = []
    missing = uncited_sentences(text)
    if missing:
        quoted = "; ".join(f'"{s[:80]}"' for s in missing[:3])
        problems.append(f"{len(missing)} sentence(s) have no citation marker: {quoted}")
    unknown = unknown_citations(text, allowed)
    if unknown:
        problems.append(f"cites {', '.join(unknown)}, which is not in the evidence (use only "
                        f"{', '.join(sorted(allowed, key=lambda s: int(s[1:])))})")
    return problems

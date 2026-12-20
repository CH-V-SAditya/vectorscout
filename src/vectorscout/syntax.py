"""Command-line syntax: tokens, references and the structure of a typed line.

A line is one or more *groups* joined by `&&` (run next only on success) or
`;` (run next regardless). A group is one or more *steps* joined by `>`
(refine: each step works on the previous step's result).

    scan > deep > [2] ; focus "agents"
    └──── group 1 ────┘ └─ group 2 ──┘

A step is a command name plus arguments, e.g. `learn "RAG"`. A step that is
only a reference, like `> [2]`, attaches to the command before it, so
`deep > [2]` means "run deep on item [2] of the previous output".

This module knows nothing about which commands exist; checking names and
arguments against the command registry happens in `commands.registry`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum


class ParseError(ValueError):
    """The line cannot be split into commands (for example an unclosed quote)."""


class Op(StrEnum):
    REFINE = ">"
    AND = "&&"
    THEN = ";"


# Typographic quotes are accepted because they arrive when pasting from documents.
_OPEN_QUOTES = {'"': '"', "\u201c": "\u201d", "\u201d": "\u201d"}


@dataclass(frozen=True)
class Token:
    text: str
    quoted: bool = False
    pos: int = 0


@dataclass(frozen=True)
class OpToken:
    op: Op
    pos: int


def tokenize(line: str) -> list[Token | OpToken]:
    """Split a line into words, quoted strings and operators.

    Only double quotes group words, so apostrophes in plain English
    ("what's new") are ordinary characters.
    """
    tokens: list[Token | OpToken] = []
    word: list[str] = []
    word_start = 0
    i = 0
    n = len(line)

    def flush() -> None:
        if word:
            tokens.append(Token("".join(word), quoted=False, pos=word_start))
            word.clear()

    while i < n:
        ch = line[i]
        if ch.isspace():
            flush()
            i += 1
        elif ch in _OPEN_QUOTES:
            flush()
            close = _OPEN_QUOTES[ch]
            end = line.find(close, i + 1)
            if end == -1 and close != '"':
                end = line.find('"', i + 1)
            if end == -1:
                raise ParseError(f"Unclosed quote starting at column {i + 1}.")
            tokens.append(Token(line[i + 1 : end], quoted=True, pos=i))
            i = end + 1
        elif ch == ">":
            flush()
            tokens.append(OpToken(Op.REFINE, i))
            i += 1
        elif ch == ";":
            flush()
            tokens.append(OpToken(Op.THEN, i))
            i += 1
        elif ch == "&" and i + 1 < n and line[i + 1] == "&":
            flush()
            tokens.append(OpToken(Op.AND, i))
            i += 2
        else:
            if not word:
                word_start = i
            word.append(ch)
            i += 1
    flush()
    return tokens


# --- References ------------------------------------------------------------

_PATH = r"\d+(?:\.\d+)*"
_ADDRESS_RE = re.compile(rf"^\[(?:(?P<all>\*)|(?P<a>{_PATH})(?:-(?P<b>{_PATH}))?)\]$")
_ENTRY_RE = re.compile(r"^#(?P<a>\d+)(?:-#?(?P<b>\d+))?$")


@dataclass(frozen=True)
class Address:
    """A reference to numbered concepts in the previous output: [1.2], [1-3], [*]."""

    text: str
    all: bool = False
    start: tuple[int, ...] = ()
    end: tuple[int, ...] | None = None

    @property
    def is_multi(self) -> bool:
        return self.all or self.end is not None


@dataclass(frozen=True)
class EntryRef:
    """A reference to session entries: #3 or #3-#7."""

    text: str
    start: int
    end: int


def _to_path(raw: str) -> tuple[int, ...]:
    return tuple(int(part) for part in raw.split("."))


def parse_address(text: str) -> Address | None:
    m = _ADDRESS_RE.match(text)
    if not m:
        return None
    if m.group("all"):
        return Address(text=text, all=True)
    start = _to_path(m.group("a"))
    if 0 in start:
        raise ParseError(f"{text}: numbering starts at 1.")
    if m.group("b") is None:
        return Address(text=text, start=start)
    end = _to_path(m.group("b"))
    if 0 in end:
        raise ParseError(f"{text}: numbering starts at 1.")
    if len(start) != len(end) or start[:-1] != end[:-1] or end[-1] < start[-1]:
        raise ParseError(
            f"{text}: a range must stay within one level and go upwards, e.g. [1-3] or [2.1-2.4]."
        )
    return Address(text=text, start=start, end=end)


def parse_entry_ref(text: str) -> EntryRef | None:
    m = _ENTRY_RE.match(text)
    if not m:
        return None
    start = int(m.group("a"))
    end = int(m.group("b") or start)
    if start == 0 or end < start:
        raise ParseError(f"{text}: entries are numbered from #1 and ranges go upwards.")
    return EntryRef(text=text, start=start, end=end)


def looks_like_reference(text: str) -> bool:
    return text.startswith("[") and text.endswith("]")


# --- Line structure --------------------------------------------------------


@dataclass
class Step:
    name: str  # lower-cased command name as typed
    args: list[Token] = field(default_factory=list)
    target: Address | None = None
    pos: int = 0

    @property
    def text(self) -> str:
        """Arguments joined back into one string (quotes removed)."""
        return " ".join(tok.text for tok in self.args).strip()


@dataclass
class Group:
    steps: list[Step]


@dataclass
class Line:
    groups: list[Group] = field(default_factory=list)
    # connectors[i] joins groups[i] and groups[i + 1]
    connectors: list[Op] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not self.groups

    @property
    def steps(self) -> list[Step]:
        return [step for group in self.groups for step in group.steps]

    @property
    def first_step(self) -> Step | None:
        return self.groups[0].steps[0] if self.groups else None


def _split(tokens: list[Token | OpToken], ops: set[Op]) -> tuple[list[list], list[Op]]:
    parts: list[list] = [[]]
    seps: list[Op] = []
    for tok in tokens:
        if isinstance(tok, OpToken) and tok.op in ops:
            parts.append([])
            seps.append(tok.op)
        else:
            parts[-1].append(tok)
    return parts, seps


def _command_step(segment: list[Token]) -> Step:
    head = segment[0]
    if head.quoted:
        raise ParseError(f'"{head.text}" is quoted; a command name comes first, e.g. learn "RAG".')
    name, args = head.text, list(segment[1:])
    # "focus: RAG", "FOCUS:RAG" and "focus RAG" are the same.
    if ":" in name:
        left, _, right = name.partition(":")
        if left.isalpha():
            name = left
            if right:
                args.insert(0, Token(right, quoted=False, pos=head.pos + len(left) + 1))
    if not name:
        raise ParseError("Missing command name.")

    step = Step(name=name.lower(), args=args, pos=head.pos)
    refs = [(i, tok) for i, tok in enumerate(args) if not tok.quoted and looks_like_reference(tok.text)]
    if refs:
        i, tok = refs[0]
        address = parse_address(tok.text)
        if address is None:
            raise ParseError(f"{tok.text} is not a valid reference. Use [2], [1.2], [1-3] or [*].")
        if len(args) != 1:
            raise ParseError(
                f"Use a reference on its own, e.g. `{step.name} {tok.text}` or `{step.name} > {tok.text}`."
            )
        step.target = address
        step.args = []
    return step


def parse_line(line: str) -> Line:
    """Parse one typed line. Raises ParseError for malformed lines."""
    tokens = tokenize(line)
    if not tokens:
        return Line()

    group_parts, connectors = _split(tokens, {Op.AND, Op.THEN})
    groups: list[Group] = []
    for g_index, group_tokens in enumerate(group_parts):
        if not group_tokens:
            where = "before" if g_index == 0 else "after"
            op = connectors[g_index - 1] if g_index else connectors[0]
            raise ParseError(f"Missing command {where} `{op}`.")
        segments, _ = _split(group_tokens, {Op.REFINE})
        steps: list[Step] = []
        for segment in segments:
            if not segment:
                raise ParseError("Missing command next to `>`.")
            only = segment[0]
            if len(segment) == 1 and not only.quoted and looks_like_reference(only.text):
                address = parse_address(only.text)
                if address is None:
                    raise ParseError(f"{only.text} is not a valid reference. Use [2], [1.2], [1-3] or [*].")
                if not steps:
                    raise ParseError(
                        f"A reference needs a command before it, e.g. `deep > {only.text}`."
                    )
                previous = steps[-1]
                if previous.target is not None or previous.args:
                    raise ParseError(
                        f"`{previous.name}` already has a subject; put {only.text} right after a "
                        "command without one, e.g. `learn > [2]`."
                    )
                previous.target = address
                continue
            steps.append(_command_step(segment))
        groups.append(Group(steps=steps))
    return Line(groups=groups, connectors=connectors)

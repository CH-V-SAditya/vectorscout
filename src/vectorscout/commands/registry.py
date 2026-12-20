"""Command specifications, argument binding and the registry.

Every command, built or planned, has a CommandSpec. Help text, completion,
syntax hints and validation are all generated from these specs, so they can
never drift apart. A spec without a handler is a planned command: it appears
in help with its phase and replies "planned for Phase N" when run.
"""

from __future__ import annotations

import difflib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from vectorscout.syntax import Step

if TYPE_CHECKING:
    from vectorscout.commands.context import CommandContext
    from vectorscout.rendering.model import Output


class Cost(StrEnum):
    FREE = "free"
    SMALL = "one small-model call"
    MID = "one mid-model call"
    FETCH = "fetch + one call"
    LESSON = "one call per lesson"

    @property
    def uses_ai(self) -> bool:
        return self is not Cost.FREE


class ArgKind(StrEnum):
    NONE = "none"  # exit
    TEXT = "text"  # learn "RAG": a subject is required (argument, reference or chained subject)
    OPTIONAL_TEXT = "optional_text"  # help [topic]
    COMPARE = "compare"  # compare A vs B
    SUBCOMMAND = "subcommand"  # path create <name>
    RAW = "raw"  # doc, pin: arguments interpreted by the handler


class BindError(ValueError):
    """The arguments do not fit the command."""


class NotBuiltYet(RuntimeError):
    def __init__(self, spec: CommandSpec) -> None:
        super().__init__(f"`{spec.name}` is planned for Phase {spec.phase} and isn't built yet.")
        self.spec = spec


@dataclass(frozen=True)
class BoundArgs:
    text: str = ""
    subcommand: str | None = None
    rest: str = ""  # text after the subcommand
    left: str = ""  # compare
    right: str = ""
    raw: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v not in ("", None, ())}


Handler = Callable[["CommandContext"], "Output | None"]


@dataclass
class CommandSpec:
    name: str
    group: str
    summary: str
    syntax: str
    accepts: str
    cost: Cost
    phase: int
    arg: ArgKind
    examples: list[tuple[str, str]] = field(default_factory=list)
    subcommands: dict[str, str] = field(default_factory=dict)  # name -> syntax
    subcommand_required: bool = True
    aliases: tuple[str, ...] = ()
    handler: Handler | None = None
    recorded: bool = True  # False for housekeeping that is not saved as a session entry

    @property
    def available(self) -> bool:
        return self.handler is not None

    @property
    def needs_subject(self) -> bool:
        return self.arg in (ArgKind.TEXT, ArgKind.COMPARE)

    def bind(self, step: Step, *, chained: bool = False) -> BoundArgs:
        """Check and bind a step's arguments.

        `chained` is true for a step after `>`: it may take its subject from the
        previous output, so a missing argument is not an error.
        """
        text = step.text
        words = [tok.text for tok in step.args]
        has_target = step.target is not None

        match self.arg:
            case ArgKind.NONE:
                if words or has_target:
                    raise BindError(f"`{self.name}` takes no arguments.")
                return BoundArgs()
            case ArgKind.TEXT:
                if not text and not has_target and not chained:
                    raise BindError(f"`{self.name}` needs {self.accepts}. Usage: {self.syntax}")
                return BoundArgs(text=text)
            case ArgKind.OPTIONAL_TEXT:
                return BoundArgs(text=text)
            case ArgKind.COMPARE:
                lowered = [w.lower() for w in words]
                if "vs" not in lowered and "vs." not in lowered:
                    raise BindError(f"Usage: {self.syntax}")
                cut = lowered.index("vs") if "vs" in lowered else lowered.index("vs.")
                left, right = " ".join(words[:cut]).strip(), " ".join(words[cut + 1 :]).strip()
                if not left or not right:
                    raise BindError(f"`compare` needs two ideas. Usage: {self.syntax}")
                return BoundArgs(left=left, right=right, text=f"{left} vs {right}")
            case ArgKind.SUBCOMMAND:
                if has_target:
                    raise BindError(f"`{self.name}` does not take a reference.")
                if not words:
                    if self.subcommand_required:
                        options = ", ".join(self.subcommands)
                        raise BindError(f"`{self.name}` needs one of: {options}.")
                    return BoundArgs()
                sub = words[0].lower()
                if sub not in self.subcommands:
                    close = difflib.get_close_matches(sub, list(self.subcommands), n=1)
                    hint = f" Did you mean `{self.name} {close[0]}`?" if close else ""
                    options = ", ".join(self.subcommands)
                    raise BindError(f"Unknown `{self.name}` option '{words[0]}'. Use: {options}.{hint}")
                rest = " ".join(words[1:]).strip()
                return BoundArgs(subcommand=sub, rest=rest, text=rest)
            case ArgKind.RAW:
                return BoundArgs(text=text, raw=tuple(words))
        raise BindError(f"`{self.name}` has an unknown argument kind.")  # pragma: no cover


class Registry:
    def __init__(self, specs: Iterable[CommandSpec] = ()) -> None:
        self._specs: dict[str, CommandSpec] = {}
        self._aliases: dict[str, str] = {}
        for spec in specs:
            self.add(spec)

    def add(self, spec: CommandSpec) -> None:
        if spec.name in self._specs or spec.name in self._aliases:
            raise ValueError(f"Duplicate command {spec.name}")
        self._specs[spec.name] = spec
        for alias in spec.aliases:
            self._aliases[alias] = spec.name

    def set_handler(self, name: str, handler: Handler) -> None:
        self._specs[name].handler = handler

    def get(self, name: str) -> CommandSpec | None:
        key = name.lower()
        return self._specs.get(self._aliases.get(key, key))

    def __contains__(self, name: str) -> bool:
        return self.get(name) is not None

    def __iter__(self):
        return iter(self._specs.values())

    @property
    def names(self) -> list[str]:
        return list(self._specs)

    def close_matches(self, word: str, n: int = 3) -> list[str]:
        candidates = list(self._specs) + list(self._aliases)
        found = difflib.get_close_matches(word.lower(), candidates, n=n, cutoff=0.6)
        return list(dict.fromkeys(self._aliases.get(f, f) for f in found))

    def groups(self) -> dict[str, list[CommandSpec]]:
        out: dict[str, list[CommandSpec]] = {}
        for spec in self._specs.values():
            out.setdefault(spec.group, []).append(spec)
        return out

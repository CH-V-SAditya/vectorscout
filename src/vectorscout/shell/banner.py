"""The VectorScout banner and tagline."""

from __future__ import annotations

from rich.console import Console
from rich.text import Text

from vectorscout import TAGLINE, __version__

# 5-row block letters for the characters in "VECTOR SCOUT".
_FONT: dict[str, list[str]] = {
    "V": ["█   █", "█   █", "█   █", " █ █ ", "  █  "],
    "E": ["█████", "█    ", "████ ", "█    ", "█████"],
    "C": [" ████", "█    ", "█    ", "█    ", " ████"],
    "T": ["█████", "  █  ", "  █  ", "  █  ", "  █  "],
    "O": [" ███ ", "█   █", "█   █", "█   █", " ███ "],
    "R": ["████ ", "█   █", "████ ", "█  █ ", "█   █"],
    "S": [" ████", "█    ", " ███ ", "    █", "████ "],
    "U": ["█   █", "█   █", "█   █", "█   █", " ███ "],
    " ": ["   ", "   ", "   ", "   ", "   "],
}
_WORD = "VECTOR SCOUT"
# A cool gradient across the letters: cyan → blue → violet.
_COLOURS = ["#22d3ee", "#22c5f0", "#38bdf8", "#3ba8f5", "#3b82f6", "#4f7cf5",
            "", "#6366f1", "#7166f0", "#8b5cf6", "#9b5cf5", "#a855f7"]

BANNER_WIDTH = sum(len(_FONT[c][0]) + 1 for c in _WORD)


def banner_lines() -> list[str]:
    return [" ".join(_FONT[c][row] for c in _WORD) for row in range(5)]


def render_banner(console: Console, plain: bool = False) -> None:
    hint = "Type help for commands, or just ask in plain English."
    if plain or console.width < BANNER_WIDTH + 2:
        console.print(f"VectorScout {__version__}", markup=False, highlight=False)
        console.print(TAGLINE, markup=False, highlight=False)
        console.print(hint, markup=False, highlight=False)
        console.print()
        return
    console.print()
    for row in range(5):
        line = Text()
        for i, ch in enumerate(_WORD):
            line.append(_FONT[ch][row] + " ", style=_COLOURS[i] or None)
        console.print(line)
    console.print()
    console.print(Text.assemble((TAGLINE, "italic"), ("   v" + __version__, "dim")))
    console.print(Text(hint, style="dim"))
    console.print()

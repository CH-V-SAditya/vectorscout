"""Entry point: `vectorscout` (interactive) or `vectorscout -c "<line>"` (one-shot)."""

from __future__ import annotations

import argparse
import sys

from vectorscout import TAGLINE, __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vectorscout", description=f"VectorScout: {TAGLINE}")
    parser.add_argument("-c", "--command", metavar="LINE", help="run one line and exit")
    parser.add_argument("--plain", action="store_true", help="plain text output, no colour")
    parser.add_argument("--version", action="version", version=f"vectorscout {__version__}")
    args = parser.parse_args(argv)

    # Imports after argument parsing keep --help and --version instant.
    from rich.console import Console

    from vectorscout.config import SettingsError, ensure_home, load_settings
    from vectorscout.shell.app import Shell
    from vectorscout.shell.ui import ScriptedUI

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    try:
        settings = load_settings()
    except SettingsError as exc:
        print(f"VectorScout settings problem: {exc}", file=sys.stderr)
        return 2
    ensure_home(settings)
    console = Console(highlight=False)

    if args.command is not None:
        return Shell(settings, console, ui=ScriptedUI(), plain=args.plain).run_once(args.command)
    return Shell(settings, console, plain=args.plain).run()

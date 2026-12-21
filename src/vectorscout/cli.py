"""Entry point: `vectorscout` (interactive) or `vectorscout -c "<line>"` (one-shot)."""

from __future__ import annotations

import argparse
import sys

from vectorscout import TAGLINE, __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vectorscout", description=f"VectorScout: {TAGLINE}")
    parser.add_argument("-c", "--command", metavar="LINE", help="run one line and exit")
    parser.add_argument("--plain", action="store_true", help="plain text output, no colour")
    parser.add_argument("--usage", nargs="?", const=30, type=int, metavar="DAYS",
                        help="model calls, tokens and estimated cost per command (default: last 30 days)")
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
    try:
        ensure_home(settings)
    except OSError as exc:
        print(f"VectorScout cannot use its data folder {settings.home} ({exc.strerror or exc}). Set "
              "VECTORSCOUT_HOME to a folder you can write to.", file=sys.stderr)
        return 2
    console = Console(highlight=False)

    if args.usage is not None:
        return _usage(settings, console, max(args.usage, 1), args.plain)
    if args.command is not None:
        ui = ScriptedUI(ask_secrets=sys.stdin.isatty())  # `-c "key set gemini"` asks without echo
        return Shell(settings, console, ui=ui, plain=args.plain).run_once(args.command)
    return Shell(settings, console, plain=args.plain).run()


def _usage(settings, console, days: int, plain: bool) -> int:
    """Print the usage report and exit (no model call, no network)."""
    import sqlite3

    from vectorscout.rendering.render import Renderer
    from vectorscout.report import usage_report
    from vectorscout.storage.db import Database, ExtensionError
    from vectorscout.storage.migrate import MigrationError

    db = Database(settings.database_file)
    try:
        Renderer(console, plain).render(usage_report(db.conn, days))
    except (sqlite3.Error, MigrationError, ExtensionError, OSError) as exc:
        print(f"VectorScout cannot read its database {settings.database_file} ({exc}).", file=sys.stderr)
        return 2
    finally:
        db.close()
    return 0

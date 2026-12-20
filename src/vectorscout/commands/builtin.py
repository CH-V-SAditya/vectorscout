"""Built-in commands that need no other services."""

from __future__ import annotations

from vectorscout.commands.context import CommandContext, ExitShell


def cmd_exit(ctx: CommandContext) -> None:
    raise ExitShell()

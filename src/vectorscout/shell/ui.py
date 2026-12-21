"""User interaction: confirmations, editable command proposals and pickers."""

from __future__ import annotations

import getpass
import sys

from rich.console import Console


class InteractiveUI:
    """Asks in the terminal using prompt_toolkit."""

    def __init__(self, console: Console) -> None:
        self.console = console

    def confirm(self, question: str) -> bool:
        from prompt_toolkit import prompt

        try:
            answer = prompt(f"{question} [y/N] ")
        except (KeyboardInterrupt, EOFError):
            return False
        return answer.strip().lower() in ("y", "yes")

    def propose(self, command_line: str) -> str | None:
        """Show the proposal pre-filled and editable; Enter runs, Ctrl+C cancels."""
        from prompt_toolkit import prompt

        self.console.print("[dim]Enter: run · edit the line first if needed · Ctrl+C: cancel[/dim]")
        try:
            edited = prompt("→ ", default=command_line)
        except (KeyboardInterrupt, EOFError):
            return None
        return edited.strip() or None

    def choose(self, title: str, options: list[str]) -> str | None:
        """Pick one option with the arrow keys; Esc or Ctrl+C cancels."""
        from prompt_toolkit.shortcuts import choice

        try:
            return choice(message=title, options=[(o, o) for o in options])
        except (KeyboardInterrupt, EOFError):
            return None

    def secret(self, question: str) -> str | None:
        from prompt_toolkit import prompt

        try:
            return prompt(question, is_password=True).strip()
        except (KeyboardInterrupt, EOFError):
            return None


def _pick_by_number_or_name(answer: str, options: list[str]) -> str | None:
    answer = answer.strip()
    if answer.isdigit() and 1 <= int(answer) <= len(options):
        return options[int(answer) - 1]
    for option in options:
        if option.lower() == answer.lower():
            return option
    return None


class PlainUI:
    """Line-based interaction with input(): used when there is no full terminal."""

    def __init__(self, console: Console) -> None:
        self.console = console

    def confirm(self, question: str) -> bool:
        try:
            return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
        except EOFError:
            return False

    def propose(self, command_line: str) -> str | None:
        self.console.print(f"→ {command_line}", markup=False, highlight=False)
        try:
            answer = input("Run it? [Y/n, or type a corrected line] ").strip()
        except EOFError:
            return None
        if answer.lower() in ("", "y", "yes"):
            return command_line
        if answer.lower() in ("n", "no"):
            return None
        return answer

    def choose(self, title: str, options: list[str]) -> str | None:
        self.console.print(title, markup=False, highlight=False)
        for i, option in enumerate(options, start=1):
            self.console.print(f"  {i}. {option}", markup=False, highlight=False)
        try:
            return _pick_by_number_or_name(input("Number or name (Enter to cancel): "), options)
        except EOFError:
            return None

    def secret(self, question: str) -> str | None:
        return _hidden(question)


class ScriptedUI:
    """Non-interactive: answers come from a fixed list (tests, one-shot mode)."""

    def __init__(
        self,
        confirm_answers: list[bool] | None = None,
        run_proposals: bool = False,
        choices: list[str] | None = None,
        secrets: list[str] | None = None,
        ask_secrets: bool = False,
    ) -> None:
        self.secrets = list(secrets or [])
        self.ask_secrets = ask_secrets  # one-shot mode in a terminal: `vectorscout -c "key set gemini"`
        self.confirm_answers = list(confirm_answers or [])
        self.run_proposals = run_proposals
        self.choices = list(choices or [])
        self.questions: list[str] = []
        self.proposals: list[str] = []
        self.pickers: list[tuple[str, list[str]]] = []

    def confirm(self, question: str) -> bool:
        self.questions.append(question)
        return self.confirm_answers.pop(0) if self.confirm_answers else False

    def propose(self, command_line: str) -> str | None:
        self.proposals.append(command_line)
        return command_line if self.run_proposals else None

    def choose(self, title: str, options: list[str]) -> str | None:
        self.pickers.append((title, list(options)))
        return _pick_by_number_or_name(self.choices.pop(0), options) if self.choices else None

    def secret(self, question: str) -> str | None:
        self.questions.append(question)
        if self.secrets:
            return self.secrets.pop(0)
        return _hidden(question) if self.ask_secrets else None


def _hidden(question: str) -> str | None:
    """Read a line without echoing it (no terminal: refuse rather than show it)."""
    if not sys.stdin.isatty():
        return None
    try:
        return getpass.getpass(question).strip()
    except (KeyboardInterrupt, EOFError):
        return None

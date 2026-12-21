"""State shared by the shell and command handlers."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from vectorscout.syntax import Step
from vectorscout.workflows.workspace import PathRef, SessionRef

if TYPE_CHECKING:
    from vectorscout.commands.registry import BoundArgs, Registry
    from vectorscout.rendering.model import Item, Output
    from vectorscout.workflows.graph import GraphWorkflow
    from vectorscout.workflows.scan import ScanWorkflow
    from vectorscout.workflows.search import SearchWorkflow
    from vectorscout.workflows.sources import SourceWorkflow
    from vectorscout.workflows.workspace import Workspace

__all__ = ["PathRef", "SessionRef"]


class ExitShell(Exception):
    """Raised by `exit` to leave the shell."""


class CommandError(Exception):
    """A handler failed in an expected way; the message is shown to the user."""


class UI(Protocol):
    """Interaction the executor and handlers may need (interactive or scripted)."""

    def confirm(self, question: str) -> bool: ...

    def propose(self, command_line: str) -> str | None:
        """Show a proposed command; return the (possibly edited) line to run, or None."""
        ...

    def choose(self, title: str, options: list[str]) -> str | None:
        """Let the user pick one option; None when cancelled."""
        ...

    def secret(self, question: str) -> str | None:
        """Ask for a secret without showing what is typed; None when cancelled."""
        ...


class Recorder(Protocol):
    """Records each line as a session entry (docs/API_FLOW.md §3.5). Only the executor calls it."""

    def begin_entry(self, typed_text: str, line_text: str | None) -> Any: ...

    def record_step(self, entry: Any, step: Any) -> None: ...

    def end_entry(self, entry: Any, status: str, last_output: Output | None) -> None: ...


@dataclass
class ShellState:
    last_output: Output | None = None
    path: PathRef | None = None
    session: SessionRef | None = None


@dataclass
class Stack:
    """The fetching workflows, built together on first use (they share one fetch pipeline)."""

    search: SearchWorkflow
    scan: ScanWorkflow
    sources: SourceWorkflow
    graph: GraphWorkflow


@dataclass
class Services:
    """Everything handlers may use; each phase adds the workflows it builds."""

    registry: Registry
    ui: UI
    workspace: Workspace | None = None
    recorder: Recorder | None = None
    stack_factory: Callable[[], Stack] | None = None  # P2+, built on first use (keeps start-up fast)
    notify: Callable[[str], None] | None = None  # a progress line while a slow command works (P6)
    documents_dir: Path | None = None  # where `doc` saves PDFs (P9)
    keys: Any = None  # shell.app.ShellKeys: `key` status, store and remove (P11)
    _stack: Stack | None = field(default=None, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def stack(self) -> Stack | None:
        with self._lock:  # the shell may build it in the background while the user types
            if self._stack is None and self.stack_factory is not None:
                self._stack = self.stack_factory()
            return self._stack

    @property
    def search(self) -> SearchWorkflow | None:
        return self.stack.search if self.stack else None

    @property
    def scan(self) -> ScanWorkflow | None:
        return self.stack.scan if self.stack else None

    @property
    def sources(self) -> SourceWorkflow | None:
        return self.stack.sources if self.stack else None

    @property
    def graph(self) -> GraphWorkflow | None:
        return self.stack.graph if self.stack else None


@dataclass
class CommandContext:
    step: Step
    args: BoundArgs
    item: Item | None
    subject: str | None
    previous: Output | None
    state: ShellState
    services: Services
    line_outputs: list[Output] = field(default_factory=list)

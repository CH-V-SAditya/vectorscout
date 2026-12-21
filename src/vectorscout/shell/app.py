"""The interactive shell: banner, prompt loop, classification of input, one-shot mode.

Stages 1–2a of docs/API_FLOW.md §2 live here; everything from parsing on is
the executor's job.
"""

from __future__ import annotations

import re
import sqlite3
import sys
import threading
from collections.abc import Callable
from contextlib import suppress
from typing import TYPE_CHECKING, Any

from rich.console import Console

from vectorscout.commands.catalog import build_registry
from vectorscout.commands.context import ExitShell, Services, ShellState, Stack
from vectorscout.commands.executor import Executor, LineResult, StepResult
from vectorscout.commands.registry import Registry
from vectorscout.config import Settings
from vectorscout.guidance.patterns import match_plain_english
from vectorscout.keys import KeyStore, KeyStoreError, OSKeyStore, looks_like_key, with_stored
from vectorscout.rendering.render import Renderer
from vectorscout.shell.banner import render_banner
from vectorscout.shell.ui import InteractiveUI, PlainUI, ScriptedUI
from vectorscout.storage.db import Database, ExtensionError
from vectorscout.storage.migrate import MigrationError
from vectorscout.syntax import ParseError, parse_line
from vectorscout.telemetry import UsageLog
from vectorscout.workflows.workspace import Workspace

if TYPE_CHECKING:
    import httpx

    from vectorscout.fetch.pipeline import FetchPipeline
    from vectorscout.knowledge.embeddings import Embedder

_NAME_RE = re.compile(r"^[A-Za-z?][\w-]*")


class Shell:
    def __init__(
        self,
        settings: Settings,
        console: Console,
        *,
        ui: InteractiveUI | PlainUI | ScriptedUI | None = None,
        plain: bool = False,
        registry: Registry | None = None,
        db: Database | None = None,
        embedder: Embedder | None = None,
        http_transport: httpx.BaseTransport | None = None,
        ai_create: Callable[..., Any] | None = None,
        limiter_options: dict[str, Any] | None = None,
        keys: KeyStore | None = None,
    ) -> None:
        self.settings = settings
        self._env_settings = settings  # what the environment and `.env` set; the keyring fills the rest
        self.keys = keys if keys is not None else OSKeyStore()
        self._keys_loaded = False
        self.keys_problem: str | None = None
        self._keys_lock = threading.Lock()
        self.console = console
        self.registry = registry or build_registry()
        self.state = ShellState()
        self.renderer = Renderer(console, plain)
        self.ui = ui or InteractiveUI(console)
        self.db = db or Database(settings.database_file)
        self.usage = UsageLog(self.db)
        self._usage_bar = None  # the bottom toolbar's usage text (interactive prompt only)
        self.workspace = Workspace(self.db, self.state)
        self.services = Services(registry=self.registry, ui=self.ui, workspace=self.workspace,
                                 recorder=self.workspace, notify=lambda text: self.renderer.message(text, "dim"),
                                 documents_dir=settings.home / "documents", keys=ShellKeys(self))
        self._started = False
        self._embedder = embedder
        self._http_transport = http_transport
        self._ai_create = ai_create
        self._limiter_options = limiter_options or {}
        self.fetch: FetchPipeline | None = None
        self.executor = Executor(
            self.services,
            self.state,
            show=self.renderer.render,
            message=self.renderer.message,
            on_step=self._log_step,
        )

    # -- start-up -------------------------------------------------------------

    def start(self) -> None:
        """Open the database and restore the active path and session.

        If the database cannot be opened, free commands still work; paths,
        sessions and recording are switched off with a message.
        """
        if self._started:
            return
        self._started = True
        try:
            self.workspace.load()
            self.services.stack_factory = self._build_stack
            self._preload_embedder()
        except (sqlite3.Error, MigrationError, ExtensionError, OSError) as exc:
            self.services.workspace = None
            self.services.recorder = None
            self.services.stack_factory = None
            self.renderer.message(f"Database unavailable ({exc}); paths, sessions and search are off.", "error")

    def _embedder_instance(self) -> Embedder:
        if self._embedder is None:
            from vectorscout.knowledge.embeddings import FastEmbedder

            self._embedder = FastEmbedder(self.settings.models_dir)
        return self._embedder

    def _preload_embedder(self) -> None:
        """Load the embedding model in the background if this database already has documents."""
        from vectorscout.knowledge.embeddings import FastEmbedder
        from vectorscout.storage.repos import documents

        embedder = self._embedder_instance()
        if isinstance(embedder, FastEmbedder) and documents.has_chunks(self.db.conn):
            embedder.preload()

    # -- API keys (Phase 11) ----------------------------------------------------

    def load_keys(self) -> Settings:
        """Settings with the keyring's keys added (read once; the environment's keys win)."""
        with self._keys_lock:
            if not self._keys_loaded:
                self._keys_loaded = True
                self.keys_problem = None
                try:
                    self.settings = with_stored(self._env_settings, self.keys)
                except KeyStoreError as exc:
                    self.settings = self._env_settings  # never keep using keys that may have been removed
                    self.keys_problem = f"Stored keys are unavailable: {exc}. Keys in .env still work."
                if self._usage_bar is not None:
                    self._usage_bar.settings = self.settings
            return self.settings

    def keys_changed(self) -> None:
        """After `key set` or `key remove`: read the keys again and rebuild the AI and fetch stack."""
        with self._keys_lock:
            self._keys_loaded = False
        self.load_keys()
        with self.services._lock:
            self.services._stack = None
        if self.fetch is not None:
            self.fetch.close()
            self.fetch = None

    def _build_stack(self) -> Stack:
        """The fetching stack, built on first use: knowledge, fetch pipeline, AI client, workflows."""
        from vectorscout.ai.client import AIClient
        from vectorscout.fetch.http import HttpClient
        from vectorscout.fetch.limiter import HostLimiter
        from vectorscout.fetch.pipeline import FetchPipeline, limit_intervals
        from vectorscout.knowledge.api import KnowledgeAPI
        from vectorscout.storage.repos import fetch_state
        from vectorscout.workflows.concepts import ConceptWorkflow
        from vectorscout.workflows.graph import GraphWorkflow
        from vectorscout.workflows.scan import ScanWorkflow
        from vectorscout.workflows.search import SearchWorkflow
        from vectorscout.workflows.sources import SourceWorkflow

        self.load_keys()
        knowledge = KnowledgeAPI(self.db, self._embedder_instance())
        intervals = limit_intervals(self.settings.semantic_scholar_api_key, self.settings.contact)
        options = {"intervals": intervals, **self._limiter_options}
        limiter = HostLimiter(self.db.path, **options)
        fetch_state.prune_fetch_log(limiter.conn)  # DATABASE.md §12: the fetch log keeps 30 days
        http = HttpClient(limiter, contact=self.settings.contact, transport=self._http_transport,
                          log=lambda **kw: fetch_state.log_fetch(limiter.conn, **kw))
        self.fetch = FetchPipeline(http, self.db, s2_api_key=self.settings.semantic_scholar_api_key,
                                   tavily_api_key=self.settings.tavily_api_key, usage=self.usage.record)
        ai = AIClient(self.settings, create=self._ai_create, usage=self.usage.record)
        concepts = ConceptWorkflow(knowledge, self.fetch, ai)
        return Stack(search=SearchWorkflow(knowledge, self.fetch, ai, concepts),
                     scan=ScanWorkflow(knowledge, self.fetch, ai, concepts),
                     sources=SourceWorkflow(knowledge, self.fetch),
                     graph=GraphWorkflow(knowledge, self.fetch, ai))

    def _warm_up(self) -> None:
        """While the user types: build the search stack and import the AI SDK (seconds, once)."""
        with suppress(Exception):
            search = self.services.search
            if search is not None and search.ai is not None:
                search.ai.warm_up()

    def close(self) -> None:
        if self.fetch is not None:
            self.fetch.close()
            self.fetch = None
        self.db.close()

    # -- input handling -------------------------------------------------------

    def handle(self, text: str) -> LineResult | None:
        """Handle one typed line. Raises ExitShell when the user leaves."""
        self.start()
        text = text.strip()
        if not text:
            return None
        if looks_like_key(text):  # never run, record, translate or echo a pasted secret
            self.renderer.message("That line looks like it contains an API key, so it was not run, sent or "
                                  "saved. To store a key, type `key set <name>` and paste the key when asked.",
                                  "warning")
            return None
        m = _NAME_RE.match(text)
        name = m.group(0).lower() if m else None
        if name is not None and name not in self.registry:
            return self._not_a_command(text, name)
        if name is not None and self._reads_as_english(text, name):
            return self._not_a_command(text, name)
        return self.run_command_line(text)

    def _reads_as_english(self, text: str, name: str) -> bool:
        """True for lines like "teach me transformers" or "explain RAG simply".

        Only bare lines (no quotes, operators or references) qualify, and only
        when a plain-English pattern reads them differently from the literal
        command, so `learn attention` still runs directly.
        """
        if any(ch in text for ch in '"\u201c[>;&#'):
            return False
        proposal = match_plain_english(text)
        if proposal is None:
            return False
        rest = text[len(name):].lstrip(": ").strip()

        def bare(line: str) -> str:  # `compare a vs b` and `compare "a" vs "b"` are the same command
            return " ".join(line.replace('"', "").lower().split())

        return bare(proposal) != bare(f"{name} {rest}")

    def run_command_line(self, text: str, typed_text: str | None = None) -> LineResult | None:
        """Parse and run a command line. `typed_text` is the user's own words when it was translated."""
        try:
            line = parse_line(text)
        except ParseError as exc:
            self.renderer.message(str(exc), "error")
            self._record_parse_failure(text, typed_text or text)
            return None
        try:
            return self.executor.run_line(line, typed_text=typed_text or text, line_text=text)
        except sqlite3.Error as exc:  # never let a storage problem end the shell
            self.renderer.message(f"Database error: {exc}", "error")
            return None

    def _record_parse_failure(self, text: str, typed_text: str) -> None:
        """A line that starts with a recorded command but cannot be parsed is kept as a failed entry."""
        recorder = self.services.recorder
        m = _NAME_RE.match(text)
        spec = self.registry.get(m.group(0)) if m else None
        if recorder is None or spec is None or not spec.recorded:
            return
        try:
            entry = recorder.begin_entry(typed_text, text)
            recorder.end_entry(entry, "failed", None)
        except sqlite3.Error as exc:
            self.renderer.message(f"Database error: {exc}", "error")

    def _translate(self, text: str) -> tuple[str | None, str | None]:
        """(command line, problem) from a stored or AI translation; only for requests of three words or a question."""
        if len(text.split()) <= 2 and not text.endswith("?"):
            return None, None
        graph = self.services.graph
        if graph is None:
            return None, None
        from vectorscout.guidance.translate import Translator

        self._translator = Translator(graph.ai, self.db.conn, self.registry)
        line = self._translator.translate(text)
        return line, self._translator.problem

    def _not_a_command(self, text: str, name: str) -> LineResult | None:
        proposal = match_plain_english(text)
        translated = False
        if proposal is None:
            proposal, problem = self._translate(text)
            translated = proposal is not None
            if problem:
                self.renderer.message(problem, "dim")
        if proposal is None:
            words = text.split()
            if len(words) <= 2 and not text.endswith("?"):
                close = self.registry.close_matches(name)
                hint = f" Did you mean: {', '.join(close)}?" if close else ""
                self.renderer.message(f"Unknown command '{name}'.{hint} Type help for the list.", "error")
            else:
                self.renderer.message(
                    "I couldn't match that to a command yet. Type help to see the commands, or try a "
                    'phrasing like "what is RAG?", "teach me RAG" or "what\'s new in agents?".',
                    "warning",
                )
            return None

        line = self.ui.propose(proposal)
        if line is None:
            if isinstance(self.ui, ScriptedUI):
                self.renderer.message(f"→ {proposal}", "success")
                self.renderer.message("Run it with that command line.", "dim")
            else:
                self.renderer.message("Cancelled.", "dim")
            return None
        if translated:
            self._translator.accepted(text)
        return self.run_command_line(line, typed_text=text)

    def _log_step(self, result: StepResult) -> None:
        try:
            if self.services.recorder is None:
                return
            session_id = self.state.session.id if self.state.session else None
            self.usage.record(command=result.command, status=result.status, latency_ms=result.latency_ms,
                              session_id=session_id)
        except Exception as exc:  # logging must never break a command
            self.renderer.message(f"(usage log unavailable: {exc})", "dim")

    # -- modes ----------------------------------------------------------------

    def prompt_text(self) -> str:
        names = [ref.name for ref in (self.state.path, self.state.session) if ref is not None]
        if names:
            return f"vectorscout [{' / '.join(names)}]> "
        return "vectorscout> "

    def run_once(self, text: str) -> int:
        """One-shot mode (`vectorscout -c "<line>"`). Returns a process exit code."""
        try:
            result = self.handle(text)
        except ExitShell:
            return 0
        finally:
            self.close()
        if result is None:
            return 1 if text.strip() else 0
        return 0 if result.status in ("ok", "partial") else 1

    def run(self) -> int:
        """Interactive loop: full prompt when possible, plain line input otherwise."""
        render_banner(self.console, plain=self.renderer.plain)
        self.start()
        threading.Thread(target=self._warm_up, name="warm-up", daemon=True).start()
        try:
            session = self._prompt_session() if sys.stdin.isatty() else None
        except Exception:  # e.g. NoConsoleScreenBufferError in Git Bash / mintty on Windows
            session = None
        if session is None:
            self._use_plain_ui()
        try:
            while True:
                try:
                    text = session.prompt(self.prompt_text()) if session else input(self.prompt_text())
                except KeyboardInterrupt:
                    continue
                except EOFError:
                    break
                try:
                    self.handle(text)
                except ExitShell:
                    break
                finally:
                    if self._usage_bar is not None:
                        self._usage_bar.refresh()  # after a command, never per keystroke
        finally:
            self.close()
        self.renderer.message("Goodbye. See you at the frontier.", "dim")
        return 0

    def _prompt_session(self):
        from prompt_toolkit import PromptSession
        from prompt_toolkit.application import get_app

        from vectorscout.shell.completion import VectorScoutCompleter, syntax_hint
        from vectorscout.shell.usage_bar import UsageBar, toolbar_line

        bar = self._usage_bar = UsageBar(lambda: self.db.conn, self.settings)
        bar.refresh()

        def toolbar() -> str:
            app = get_app()
            hint = syntax_hint(app.current_buffer.text, self.registry) or ""
            return toolbar_line(hint, bar.text, app.output.get_size().columns)

        return PromptSession(
            history=key_safe_history(str(self.settings.history_file)),
            completer=VectorScoutCompleter(self.registry, self.state, providers=self._name_providers()),
            complete_while_typing=False,
            bottom_toolbar=toolbar,
        )

    def _name_providers(self) -> dict:
        def names(kind: str):
            def provide() -> list[str]:
                ws = self.services.workspace
                if ws is None:
                    return []
                try:
                    return ws.path_names() if kind == "path" else ws.session_names()
                except sqlite3.Error:
                    return []
            return provide

        return {"path": names("path"), "session": names("session")}

    def _use_plain_ui(self) -> None:
        if isinstance(self.ui, InteractiveUI):
            self.ui = PlainUI(self.console)
            self.services.ui = self.ui


class ShellKeys:
    """What `key` commands may do: status, store and remove; the shell picks up the change at once."""

    def __init__(self, shell: Shell) -> None:
        self._shell = shell

    @property
    def where(self) -> str:
        return self._shell.keys.where

    def sources(self) -> dict[str, str | None]:
        """Per key name: 'environment', 'keyring' or None (never the key itself)."""
        from vectorscout.keys import KEYS

        shell = self._shell
        settings = shell.load_keys()
        return {k.name: ("environment" if getattr(shell._env_settings, k.field) else
                         "keyring" if getattr(settings, k.field) else None) for k in KEYS.values()}

    def settings(self) -> Settings:
        return self._shell.load_keys()

    @property
    def problem(self) -> str | None:
        return self._shell.keys_problem

    def store(self, name: str, value: str) -> None:
        self._shell.keys.set(name, value)
        self._shell.keys_changed()

    def has_stored(self, name: str) -> bool:
        """Raises KeyStoreError when the keyring cannot be read."""
        return self._shell.keys.get(name) is not None

    def remove(self, name: str) -> bool:
        removed = self._shell.keys.delete(name)
        if removed:
            self._shell.keys_changed()
        return removed


def key_safe_history(path: str):
    """The prompt's history file, which never keeps a line that looks like it contains a key."""
    from prompt_toolkit.history import FileHistory

    class KeySafeHistory(FileHistory):
        def append_string(self, string: str) -> None:
            if not looks_like_key(string):
                super().append_string(string)

    return KeySafeHistory(path)


"""Paths, sessions and the recorder (PLAN.md §3.8–3.9, docs/API_FLOW.md §3.5, §6.1).

`Workspace` is the single place that changes the active path and session.
It also implements the Recorder used by the executor, so every recorded
line goes through `begin_entry` → `record_step` → `end_entry` and no command
can skip recording. No SQL here: it calls `storage.repos`.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

from vectorscout.rendering.model import Output, output_from_dict, output_to_dict
from vectorscout.storage.db import Database
from vectorscout.storage.repos import app_state
from vectorscout.storage.repos import docs as docs_repo
from vectorscout.storage.repos import paths as path_repo
from vectorscout.storage.repos import sessions as session_repo
from vectorscout.storage.repos.paths import NameTaken, PathRow, PathSummary
from vectorscout.storage.repos.sessions import EntryRow, RecallHit, SessionRow, SessionSummary, StepRow
from vectorscout.syntax import EntryRef

NAME_MAX = 64
_BAD_NAME = re.compile(r"^#|[\[\]\"\u201c\u201d>;&]")


RECALL_MAX_TERMS = 25


def _whole_word(term: str) -> re.Pattern[str]:
    """The term as whole words; acronyms ("RAG") keep their case, other names ignore it."""
    from vectorscout.knowledge.dictionary import is_exact_case

    body = r"[\s\-_]+".join(re.escape(part) for part in re.split(r"[\s\-_]+", term.strip()) if part)
    flags = 0 if is_exact_case(term) and len(term) <= 6 else re.IGNORECASE
    return re.compile(rf"(?<![\w]){body}(?![\w])", flags)


class WorkspaceError(Exception):
    """An expected problem (unknown name, name taken...); the message is shown to the user."""


@dataclass(frozen=True)
class PathRef:
    id: int
    name: str


@dataclass(frozen=True)
class SessionRef:
    id: int
    name: str


class StateLike(Protocol):
    path: PathRef | None
    session: SessionRef | None
    last_output: Output | None


class StepLike(Protocol):
    command: str
    status: str
    output: Output | None
    message: str | None
    latency_ms: int
    group_index: int
    args: dict
    target: str | None


@dataclass
class EntryHandle:
    entry_id: int
    seq: int
    session_id: int
    path_id: int | None
    next_step: int = 0
    path_ids: set[int] = field(default_factory=set)


@dataclass(frozen=True)
class TimelineEntry:
    entry: EntryRow
    steps: list[StepRow]

    @property
    def preview(self) -> str:
        if self.entry.kind == "note":
            return ""
        for step in self.steps:
            if step.status == "ok" and step.output:
                return _output_preview(step.output)
        for step in self.steps:
            if step.message:
                return step.message
        return ""


def _output_preview(data: dict[str, Any]) -> str:
    if data.get("title"):
        return data["title"]
    for block in data.get("blocks", []):
        text = block.get("text") or block.get("title")
        if not text and block.get("type") == "items" and block.get("items"):
            text = block["items"][0].get("label")
        if text:
            return text
    return ""


def clean_name(raw: str, what: str) -> str:
    name = " ".join(raw.split())
    if not name:
        raise WorkspaceError(f"Give the {what} a name.")
    if len(name) > NAME_MAX:
        raise WorkspaceError(f"{what.capitalize()} names are at most {NAME_MAX} characters.")
    if _BAD_NAME.search(name):
        raise WorkspaceError(f"A {what} name cannot start with # or contain brackets, quotes, >, ; or &.")
    return name


class Workspace:
    def __init__(self, db: Database, state: StateLike, today: dt.date | None = None) -> None:
        self.db = db
        self.state = state
        self._today = today
        self._concept_index = None  # kept between `recall`s: building its dictionary costs ~100 ms

    @property
    def conn(self):
        return self.db.conn

    # -- start-up ---------------------------------------------------------------

    def load(self) -> None:
        """Restore the active path and session (and its last output) from app_state."""
        conn = self.conn
        path_id = app_state.get_int(conn, app_state.ACTIVE_PATH)
        path = path_repo.get(conn, path_id) if path_id else None
        self.state.path = PathRef(path.id, path.name) if path and not path.archived else None
        session_id = app_state.get_int(conn, app_state.ACTIVE_SESSION)
        session = session_repo.get(conn, session_id) if session_id else None
        if session and not session.archived:
            self.state.session = SessionRef(session.id, session.name)
            self._restore_last_output(session.id)
        else:
            self.state.session = None

    def _restore_last_output(self, session_id: int) -> None:
        data = session_repo.last_output(self.conn, session_id)
        try:
            self.state.last_output = output_from_dict(data) if data else None
        except (KeyError, TypeError, ValueError):
            self.state.last_output = None  # an unreadable saved output must not block the session

    def _set_path(self, path: PathRow | None) -> None:
        self.state.path = PathRef(path.id, path.name) if path else None
        app_state.put(self.conn, app_state.ACTIVE_PATH, path.id if path else None)
        # No session link here: a session is linked to a path when it records
        # an entry there (or by `session new` / `session link`), not by passing through.

    def _set_session(self, session: SessionRow | None) -> None:
        self.state.session = SessionRef(session.id, session.name) if session else None
        app_state.put(self.conn, app_state.ACTIVE_SESSION, session.id if session else None)

    # -- paths ------------------------------------------------------------------

    def _active_path(self, name: str) -> PathRow:
        path = path_repo.get_active(self.conn, name)
        if path is None:
            archived = path_repo.get_any(self.conn, name)
            if archived is not None:
                raise WorkspaceError(f"Path '{name}' is archived. See it with: path list all")
            raise WorkspaceError(f"No path named '{name}'. Create it with: path create {name}")
        return path

    def create_path(self, raw_name: str) -> PathRow:
        name = clean_name(raw_name, "path")
        with self.db.transaction():
            try:
                path = path_repo.create(self.conn, name)
            except NameTaken:
                raise WorkspaceError(
                    f"A path named '{name}' already exists. Switch to it with: switch {name}"
                ) from None
            self._set_path(path)
        return path

    def list_paths(self, include_archived: bool = False) -> list[PathSummary]:
        return path_repo.list_paths(self.conn, include_archived)

    def path_names(self) -> list[str]:
        return [p.path.name for p in self.list_paths()]

    def switch(self, name: str) -> PathRow:
        path = self._active_path(name.strip())
        with self.db.transaction():
            self._set_path(path)
        return path

    def merge_paths(self, a_name: str, b_name: str, raw_new: str) -> tuple[PathRow, PathRow, PathRow]:
        new_name = clean_name(raw_new, "path")
        a, b = self._active_path(a_name), self._active_path(b_name)
        if a.id == b.id:
            raise WorkspaceError("Choose two different paths to merge.")
        try:
            merged = path_repo.merge(self.conn, a, b, new_name)
        except NameTaken:
            raise WorkspaceError(f"A path named '{new_name}' already exists.") from None
        if self.state.path and self.state.path.id in (a.id, b.id):
            with self.db.transaction():
                self._set_path(merged)
        return a, b, merged

    def restore_path(self, name: str) -> list[PathRow]:
        merged = self._active_path(name)
        if not path_repo.merge_sources(self.conn, merged.id):
            raise WorkspaceError(f"Path '{merged.name}' was not made by a merge, so there is nothing to restore.")
        try:
            sources = path_repo.restore(self.conn, merged)
        except NameTaken as exc:
            raise WorkspaceError(f"Can't restore: another active path is already called '{exc}'.") from None
        if self.state.path and self.state.path.id == merged.id:
            with self.db.transaction():
                self._set_path(sources[0] if sources else None)
        return sources

    # -- sessions ---------------------------------------------------------------

    def _active_session(self, name: str) -> SessionRow:
        session = session_repo.get_active(self.conn, name)
        if session is None:
            if session_repo.get_any(self.conn, name) is not None:
                raise WorkspaceError(f"Session '{name}' is archived (merged). See it with: session list all")
            raise WorkspaceError(f"No session named '{name}'. See your sessions with: session list all")
        return session

    def current_session(self) -> SessionRow:
        if self.state.session is None:
            raise WorkspaceError("No session yet. Start one with: session new <name>")
        session = session_repo.get(self.conn, self.state.session.id)
        if session is None:
            self._set_session(None)
            raise WorkspaceError("The current session no longer exists. Start one with: session new <name>")
        return session

    def new_session(self, raw_name: str) -> SessionRow:
        name = clean_name(raw_name, "session")
        with self.db.transaction():
            try:
                session = session_repo.create(self.conn, name)
            except NameTaken:
                raise WorkspaceError(
                    f"A session named '{name}' already exists. Continue it with: session open {name}"
                ) from None
            self._set_session(session)
            if self.state.path:
                session_repo.link(self.conn, session.id, self.state.path.id, "auto")
        self.state.last_output = None
        return session

    def open_session(self, name: str, preview: int = 5) -> tuple[SessionRow, list[TimelineEntry]]:
        session = self._active_session(name.strip())
        with self.db.transaction():
            self._set_session(session)
            session_repo.touch(self.conn, session.id)
        self._restore_last_output(session.id)
        return session, self.timeline(session.id, last=preview)

    def list_sessions(self, include_all: bool = False) -> list[SessionSummary]:
        if include_all or self.state.path is None:
            return session_repo.list_sessions(self.conn, None, include_archived=include_all)
        return session_repo.list_sessions(self.conn, self.state.path.id)

    def session_names(self) -> list[str]:
        return [s.session.name for s in session_repo.list_sessions(self.conn)]

    def timeline(self, session_id: int | None = None, last: int | None = None) -> list[TimelineEntry]:
        sid = session_id if session_id is not None else self.current_session().id
        rows = session_repo.entries(self.conn, sid, last=last)
        by_entry = session_repo.steps(self.conn, [e.id for e in rows])
        return [TimelineEntry(e, by_entry[e.id]) for e in rows]

    def rename_session(self, raw_name: str) -> tuple[str, SessionRow]:
        session = self.current_session()
        name = clean_name(raw_name, "session")
        try:
            with self.db.transaction():
                session_repo.rename(self.conn, session.id, name)
        except NameTaken:
            raise WorkspaceError(f"A session named '{name}' already exists.") from None
        renamed = session_repo.get(self.conn, session.id)
        assert renamed is not None
        self._set_session(renamed)
        return session.name, renamed

    def describe_delete(self, name: str) -> tuple[SessionRow, int, list[SessionRow]]:
        """What `session delete` would remove: the session, its entry count, originals to restore."""
        session = self._active_session(name.strip())
        count = session_repo.max_seq(self.conn, session.id)
        return session, count, session_repo.merge_sources(self.conn, session.id)

    def delete_session(self, session: SessionRow) -> list[SessionRow]:
        """Hard-delete a session. A merged session first gives back its originals."""
        restored: list[SessionRow] = []
        if session_repo.merge_sources(self.conn, session.id):
            restored = self._restore_session(session)
        session_repo.delete(self.conn, session.id)
        if self.state.session and self.state.session.id == session.id:
            with self.db.transaction():
                self._set_session(None)
            self.state.last_output = None
        return restored

    def merge_sessions(self, a_name: str, b_name: str, raw_new: str) -> tuple[SessionRow, SessionRow, SessionRow]:
        new_name = clean_name(raw_new, "session")
        a, b = self._active_session(a_name), self._active_session(b_name)
        if a.id == b.id:
            raise WorkspaceError("Choose two different sessions to merge.")
        try:
            merged = session_repo.merge(self.conn, a, b, new_name)
        except NameTaken:
            raise WorkspaceError(f"A session named '{new_name}' already exists.") from None
        if self.state.session and self.state.session.id in (a.id, b.id):
            with self.db.transaction():
                self._set_session(merged)
        return a, b, merged

    def restore_session(self, name: str) -> list[SessionRow]:
        merged = self._active_session(name.strip())
        if not session_repo.merge_sources(self.conn, merged.id):
            raise WorkspaceError(f"Session '{merged.name}' was not made by a merge, so there is nothing to restore.")
        return self._restore_session(merged)

    def _restore_session(self, merged: SessionRow) -> list[SessionRow]:
        try:
            sources = session_repo.restore(self.conn, merged)
        except NameTaken as exc:
            raise WorkspaceError(f"Can't restore: another active session is already called '{exc}'.") from None
        if self.state.session and self.state.session.id == merged.id:
            latest = max(sources, key=lambda s: (s.last_active_at, s.id)) if sources else None
            with self.db.transaction():
                self._set_session(latest)
            if latest:
                self._restore_last_output(latest.id)
        return sources

    def link_session(self, session_name: str, path_name: str, unlink: bool = False) -> tuple[SessionRow, PathRow]:
        session = self._active_session(session_name)
        path = self._active_path(path_name)
        with self.db.transaction():
            if unlink:
                if not session_repo.unlink(self.conn, session.id, path.id):
                    raise WorkspaceError(f"Session '{session.name}' is not linked to path '{path.name}'.")
            else:
                session_repo.link(self.conn, session.id, path.id, "manual")
        return session, path

    # -- documents (P9) ---------------------------------------------------------

    def session_named(self, name: str) -> SessionRow:
        """Any session by name, archived and merged ones included (`doc session <name>`)."""
        row = session_repo.get_any(self.conn, " ".join(name.split()))
        if row is None:
            raise WorkspaceError(f"No session named '{name}'. See them all with: session list all")
        return row

    def path_sessions(self, path_id: int) -> list[SessionRow]:
        """The active sessions linked to a path, oldest first (`doc path`)."""
        return sorted((s.session for s in session_repo.list_sessions(self.conn, path_id)), key=lambda r: r.id)

    def record_document(self, *, title: str, file_path: str, scope: str, format: str,
                        session_id: int | None) -> None:
        with self.db.transaction():
            docs_repo.record(self.conn, title=title, file_path=file_path, scope=scope, format=format,
                             session_id=session_id)

    # -- notes, pins, recall ----------------------------------------------------

    def note(self, text: str) -> int:
        text = text.strip()
        if not text:
            raise WorkspaceError('Write the note in quotes: note "<text>"')
        session = self.ensure_session()
        path_id = self.state.path.id if self.state.path else None
        with self.db.transaction():
            _, seq = session_repo.add_entry(self.conn, session.id, kind="note", typed_text=text,
                                            line_text=None, path_id=path_id, status="ok")
            if path_id:
                session_repo.link(self.conn, session.id, path_id, "auto")
        return seq

    def pin(self, ref: EntryRef | None) -> list[int]:
        session = self.current_session()
        if ref is None:
            last = session_repo.last_command_entry(self.conn, session.id)
            if last is None:
                raise WorkspaceError("Nothing to pin yet: run a command first, or pin an entry like #3.")
            start = end = last.seq
        else:
            start, end = ref.start, ref.end
            top = session_repo.max_seq(self.conn, session.id)
            if end > top:
                raise WorkspaceError(f"This session has entries #1–#{top}." if top else "This session is empty.")
        return session_repo.set_pinned(self.conn, session.id, start, end)

    def recall(self, text: str, everywhere: bool = False) -> list[RecallHit]:
        text = text.strip()
        if not text:
            raise WorkspaceError("What should I recall? Usage: recall [all] <concept>")
        path_id = None if everywhere or self.state.path is None else self.state.path.id
        terms = self.recall_terms(text)
        hits = session_repo.search_entries(self.conn, terms, path_id)
        patterns = [_whole_word(t) for t in terms]
        return [hit for hit, haystack in hits if any(p.search(haystack) for p in patterns)]

    def recall_terms(self, text: str) -> list[str]:
        """The text plus, when it names a known concept, the concept's other names ("RAG" also finds
        "retrieval-augmented generation"). Short names count only as exact-case acronyms."""
        from vectorscout.knowledge.concepts import ConceptIndex
        from vectorscout.knowledge.dictionary import GENERIC, is_exact_case, normalize

        terms = [text]
        if self._concept_index is None:
            self._concept_index = ConceptIndex(self.db)
        index = self._concept_index
        res = index.resolve(text)
        concepts = [res.concept] if res.concept else res.candidates[:3]
        for concept in concepts:
            for alias in index.aliases(concept.id):
                norm = normalize(alias)
                if norm in GENERIC or (len(norm) < 4 and not is_exact_case(alias)):
                    continue
                if alias.lower() not in (t.lower() for t in terms):
                    terms.append(alias)
                if len(terms) >= RECALL_MAX_TERMS:
                    break
        return terms

    # -- recorder -----------------------------------------------------------------

    def _today_name(self) -> str:
        return (self._today or dt.date.today()).isoformat()

    def ensure_session(self) -> SessionRow:
        """The current session, or today's date-named session (created if needed)."""
        if self.state.session is not None:
            session = session_repo.get(self.conn, self.state.session.id)
            if session is not None and not session.archived:
                return session
        name = self._today_name()
        with self.db.transaction():
            session = session_repo.get_active(self.conn, name) or session_repo.create(self.conn, name)
            self._set_session(session)
            if self.state.path:
                session_repo.link(self.conn, session.id, self.state.path.id, "auto")
        return session

    def begin_entry(self, typed_text: str, line_text: str | None) -> EntryHandle:
        session = self.ensure_session()
        path_id = self.state.path.id if self.state.path else None
        with self.db.transaction():
            entry_id, seq = session_repo.add_entry(
                self.conn, session.id, kind="command", typed_text=typed_text,
                line_text=line_text if line_text != typed_text else None, path_id=path_id,
            )
            if path_id:
                session_repo.link(self.conn, session.id, path_id, "auto")
        return EntryHandle(entry_id, seq, session.id, path_id, path_ids={path_id} if path_id else set())

    def record_step(self, entry: EntryHandle, step: StepLike) -> None:
        path_id = self.state.path.id if self.state.path else None
        output = output_to_dict(step.output) if step.output is not None and step.status != "withheld" else None
        with self.db.transaction():
            session_repo.add_step(
                self.conn, entry.entry_id, step_index=entry.next_step, group_index=step.group_index,
                command=step.command, args=step.args, target=step.target, path_id=path_id,
                status=step.status, message=step.message, output=output, latency_ms=step.latency_ms,
            )
            if path_id and path_id not in entry.path_ids:
                session_repo.link(self.conn, entry.session_id, path_id, "auto")
                entry.path_ids.add(path_id)
        entry.next_step += 1

    def end_entry(self, entry: EntryHandle, status: str, last_output: Output | None) -> None:
        with self.db.transaction():
            session_repo.set_entry_status(self.conn, entry.entry_id, status)
            if last_output is not None:
                session_repo.set_last_output(self.conn, entry.session_id, output_to_dict(last_output))
            else:
                session_repo.touch(self.conn, entry.session_id)

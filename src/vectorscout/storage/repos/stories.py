"""Stories: the same news from several sources, merged once and summarized once (docs/DATABASE.md §8)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, field

from vectorscout.storage.db import transaction


@dataclass(frozen=True)
class FeedDocument:
    """A recently fetched document with what ranking needs."""

    id: int
    title: str
    kind: str
    published_at: str | None
    fetched_at: str
    weight: float  # the strongest source that carried it
    sources: int
    upvotes: int


@dataclass
class StoryRow:
    id: int
    title: str
    first_seen_at: str
    lead_document_id: int
    follows_story_id: int | None
    category: str | None
    relevance: str | None
    summary: dict | None
    document_ids: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class StorySignals:
    story_id: int
    sources: int  # distinct sources across the story's documents
    weight: float
    upvotes: int
    latest: str | None  # newest publication (or fetch) time
    source_names: tuple[str, ...]


def unassigned_documents(conn: sqlite3.Connection, since: str, *, include_list_only: bool = False,
                         ids: Sequence[int] | None = None) -> list[FeedDocument]:
    """Documents a followed source brought since `since` (ISO UTC) that belong to no story yet.

    Papers only arXiv's daily lists carried are left out unless asked for: hundreds arrive each day, and
    the ones that matter are also picked up by Hugging Face Daily Papers or a blog.
    """
    only = ""
    params: list = []
    if ids is not None:
        if not ids:
            return []
        only = f" AND d.id IN ({','.join('?' * len(ids))})"
        params += list(ids)
    # Recent = published in the window; a paper also counts when a curated source first carried it in the
    # window (Hugging Face often picks a paper days after arXiv announced it).
    rows = conn.execute(
        "SELECT d.id, d.title, d.kind, d.published_at, d.fetched_at, max(s.weight), count(DISTINCT s.id), "
        "coalesce(max(ds.upvotes), 0), sum(s.kind <> 'arxiv_rss') "
        "FROM documents d JOIN document_sources ds ON ds.document_id = d.id JOIN sources s ON s.id = ds.source_id "
        "WHERE NOT EXISTS (SELECT 1 FROM story_documents sd WHERE sd.document_id = d.id)" + only +
        " GROUP BY d.id HAVING max(coalesce(d.published_at, d.fetched_at) >= ? "
        "   OR (d.kind = 'paper' AND s.kind <> 'arxiv_rss' AND ds.first_seen_at >= ?)) "
        "ORDER BY coalesce(d.published_at, d.fetched_at)", params + [since, since])
    return [FeedDocument(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7]) for r in rows
            if include_list_only or r[8] > 0]


def recent_stories(conn: sqlite3.Connection, since: str) -> list[StoryRow]:
    """Stories with a document published (or first seen) since `since`."""
    rows = conn.execute(
        "SELECT * FROM stories st WHERE st.first_seen_at >= ? OR EXISTS (SELECT 1 FROM story_documents sd "
        "JOIN documents d ON d.id = sd.document_id WHERE sd.story_id = st.id "
        "AND coalesce(d.published_at, d.fetched_at) >= ?) ORDER BY id", (since, since)).fetchall()
    return _with_documents(conn, [_story(r) for r in rows])


def get_many(conn: sqlite3.Connection, ids: Sequence[int]) -> dict[int, StoryRow]:
    if not ids:
        return {}
    rows = conn.execute(f"SELECT * FROM stories WHERE id IN ({','.join('?' * len(ids))})", list(ids)).fetchall()
    return {s.id: s for s in _with_documents(conn, [_story(r) for r in rows])}


def stories_of_documents(conn: sqlite3.Connection, doc_ids: Sequence[int]) -> dict[int, int]:
    """document_id → story_id."""
    if not doc_ids:
        return {}
    marks = ",".join("?" * len(doc_ids))
    return {r[0]: r[1] for r in conn.execute(
        f"SELECT document_id, story_id FROM story_documents WHERE document_id IN ({marks})", list(doc_ids))}


def _story(r: sqlite3.Row) -> StoryRow:
    summary = json.loads(r["summary_json"]) if r["summary_json"] else None
    return StoryRow(r["id"], r["title"], r["first_seen_at"], r["lead_document_id"], r["follows_story_id"],
                    r["category"], r["relevance"], summary)


def _with_documents(conn: sqlite3.Connection, stories: list[StoryRow]) -> list[StoryRow]:
    if not stories:
        return stories
    by_id = {s.id: s for s in stories}
    marks = ",".join("?" * len(by_id))
    for story_id, doc_id in conn.execute(
            f"SELECT story_id, document_id FROM story_documents WHERE story_id IN ({marks}) ORDER BY document_id",
            list(by_id)):
        by_id[story_id].document_ids.append(doc_id)
    return stories


def create(conn: sqlite3.Connection, title: str, lead_document_id: int, document_ids: Sequence[int],
           follows_story_id: int | None = None) -> int:
    with transaction(conn):
        cur = conn.execute("INSERT INTO stories (title, lead_document_id, follows_story_id) VALUES (?, ?, ?)",
                           (title, lead_document_id, follows_story_id))
        story_id = cur.lastrowid
        conn.executemany("INSERT OR IGNORE INTO story_documents (story_id, document_id) VALUES (?, ?)",
                         [(story_id, d) for d in document_ids])
        return story_id


def add_documents(conn: sqlite3.Connection, story_id: int, document_ids: Sequence[int],
                  lead_document_id: int | None = None) -> None:
    with transaction(conn):
        conn.executemany("INSERT OR IGNORE INTO story_documents (story_id, document_id) VALUES (?, ?)",
                         [(story_id, d) for d in document_ids])
        if lead_document_id is not None:
            conn.execute("UPDATE stories SET lead_document_id = ? WHERE id = ?", (lead_document_id, story_id))


def signals(conn: sqlite3.Connection, story_ids: Sequence[int]) -> dict[int, StorySignals]:
    if not story_ids:
        return {}
    marks = ",".join("?" * len(story_ids))
    rows = conn.execute(
        "SELECT sd.story_id, count(DISTINCT s.id), max(s.weight), coalesce(max(ds.upvotes), 0), "
        "max(max(coalesce(d.published_at, d.fetched_at), "
        "        CASE WHEN d.kind = 'paper' AND s.kind <> 'arxiv_rss' THEN ds.first_seen_at ELSE '' END)), "
        "group_concat(DISTINCT s.name) "
        "FROM story_documents sd JOIN documents d ON d.id = sd.document_id "
        "JOIN document_sources ds ON ds.document_id = d.id JOIN sources s ON s.id = ds.source_id "
        f"WHERE sd.story_id IN ({marks}) GROUP BY sd.story_id", list(story_ids))
    return {r[0]: StorySignals(r[0], r[1], r[2], r[3], r[4], tuple(sorted((r[5] or "").split(","))))
            for r in rows}


def source_names(conn: sqlite3.Connection, doc_ids: Sequence[int]) -> dict[int, list[str]]:
    """document_id → names of the followed sources that carried it (strongest first)."""
    if not doc_ids:
        return {}
    marks = ",".join("?" * len(doc_ids))
    out: dict[int, list[str]] = {}
    for doc_id, name in conn.execute(
            f"SELECT ds.document_id, s.name FROM document_sources ds JOIN sources s ON s.id = ds.source_id "
            f"WHERE ds.document_id IN ({marks}) ORDER BY s.weight DESC, s.name", list(doc_ids)):
        out.setdefault(doc_id, []).append(name)
    return out


def save_summaries(conn: sqlite3.Connection, rows: Sequence[tuple[int, dict, str, str, str]]) -> None:
    """(story_id, summary, category, relevance, model) — written once, never paid for again."""
    with transaction(conn):
        conn.executemany(
            "UPDATE stories SET summary_json = ?, category = ?, relevance = ?, summary_model = ? WHERE id = ?",
            [(json.dumps(summary, ensure_ascii=False), category, relevance, model, sid)
             for sid, summary, category, relevance, model in rows])


def mark_shown(conn: sqlite3.Connection, story_ids: Sequence[int]) -> None:
    with transaction(conn):
        conn.executemany("UPDATE stories SET shown_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
                         [(s,) for s in story_ids])

"""Phase 7 caches: `output_cache`, `nl_translations`, `concept_intros` (docs/DATABASE.md §10)."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

from vectorscout.storage.db import transaction


@dataclass(frozen=True)
class CachedOutput:
    output: dict
    fingerprint: str
    model: str
    hits: int


def get_output(conn: sqlite3.Connection, command: str, subject_key: str, version: int) -> CachedOutput | None:
    row = conn.execute("SELECT output_json, source_fingerprint, model, hits FROM output_cache "
                       "WHERE command = ? AND subject_key = ? AND template_version = ?",
                       (command, subject_key, version)).fetchone()
    if row is None:
        return None
    return CachedOutput(json.loads(row[0]), row[1], row[2], row[3])


def count_hit(conn: sqlite3.Connection, command: str, subject_key: str, version: int) -> None:
    conn.execute("UPDATE output_cache SET hits = hits + 1 WHERE command = ? AND subject_key = ? "
                 "AND template_version = ?", (command, subject_key, version))


def put_output(conn: sqlite3.Connection, command: str, subject_key: str, version: int, output: dict,
               fingerprint: str, model: str) -> None:
    conn.execute("INSERT OR REPLACE INTO output_cache (command, subject_key, template_version, output_json, "
                 "source_fingerprint, model) VALUES (?, ?, ?, ?, ?, ?)",
                 (command, subject_key, version, json.dumps(output, ensure_ascii=False), fingerprint, model))


def cached_subjects(conn: sqlite3.Connection, command: str, version: int, keys: list[str]) -> set[str]:
    """Which of these subjects already have a cached answer (for the cost guard's "already free" count)."""
    if not keys:
        return set()
    marks = ",".join("?" * len(keys))
    rows = conn.execute(f"SELECT subject_key FROM output_cache WHERE command = ? AND template_version = ? "
                        f"AND subject_key IN ({marks})", (command, version, *keys))
    return {r[0] for r in rows}


# -- plain-English translations ---------------------------------------------------------------------


def translation(conn: sqlite3.Connection, text_norm: str) -> tuple[str, str, int] | None:
    row = conn.execute("SELECT command_line, origin, accepted_count FROM nl_translations WHERE text_norm = ?",
                       (text_norm,)).fetchone()
    return (row[0], row[1], row[2]) if row else None


def save_translation(conn: sqlite3.Connection, text_norm: str, command_line: str, origin: str) -> None:
    conn.execute("INSERT INTO nl_translations (text_norm, command_line, origin) VALUES (?, ?, ?) "
                 "ON CONFLICT(text_norm) DO UPDATE SET command_line = excluded.command_line, origin = excluded.origin, "
                 "last_used_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')", (text_norm, command_line, origin))


def accept_translation(conn: sqlite3.Connection, text_norm: str) -> None:
    conn.execute("UPDATE nl_translations SET accepted_count = accepted_count + 1, "
                 "last_used_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE text_norm = ?", (text_norm,))


# -- Wikipedia introductions ------------------------------------------------------------------------


@dataclass(frozen=True)
class Intro:
    concept_id: str
    url: str
    title: str
    text: str  # empty: the article has no usable introduction


def intro(conn: sqlite3.Connection, concept_id: str) -> Intro | None:
    row = conn.execute("SELECT concept_id, url, title, text FROM concept_intros WHERE concept_id = ?",
                       (concept_id,)).fetchone()
    return Intro(*row) if row else None


def save_intro(conn: sqlite3.Connection, item: Intro) -> None:
    conn.execute("INSERT OR REPLACE INTO concept_intros (concept_id, url, title, text) VALUES (?, ?, ?, ?)",
                 (item.concept_id, item.url, item.title, item.text))


# -- learning progress per path ---------------------------------------------------------------------


_RANK = {"unknown": 0, "learning": 1, "learned": 2}


def mark_concept(conn: sqlite3.Connection, path_id: int, concept_id: str, status: str) -> None:
    """Raise a concept's status in a path (never lowers it: learned stays learned)."""
    with transaction(conn):
        row = conn.execute("SELECT status FROM path_concepts WHERE path_id = ? AND concept_id = ?",
                           (path_id, concept_id)).fetchone()
        if row is None:
            conn.execute("INSERT INTO path_concepts (path_id, concept_id, status) VALUES (?, ?, ?)",
                         (path_id, concept_id, status))
        elif _RANK[status] > _RANK[row[0]]:
            conn.execute("UPDATE path_concepts SET status = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
                         "WHERE path_id = ? AND concept_id = ?", (status, path_id, concept_id))


def concept_status(conn: sqlite3.Connection, path_id: int, concept_id: str) -> str | None:
    row = conn.execute("SELECT status FROM path_concepts WHERE path_id = ? AND concept_id = ?",
                       (path_id, concept_id)).fetchone()
    return row[0] if row else None

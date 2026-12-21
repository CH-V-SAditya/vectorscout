"""Stories: grouping the same news from several sources, follow-ups, and ranking (PLAN.md Phase 4).

Pure logic; the Knowledge API feeds it rows and vectors and stores the result.

- Two documents whose opening (title and first paragraph) vectors have a cosine
  similarity of at least 0.90 are the same story.
- A new story at 0.80–0.90 to an earlier one "builds on" it ("UPDATE: builds on …").
- Without vectors, only identical normalized titles are merged.
- Ranking needs no AI: how many sources carry the story, how much those sources
  count, community upvotes, and how recent it is.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

import numpy as np

from vectorscout.storage.repos.stories import FeedDocument, StorySignals

MERGE_SIMILARITY = 0.90
FOLLOW_SIMILARITY = 0.80
SHORTLIST = 8
PER_SOURCE = 2  # one prolific feed must not fill the list

_WORD = re.compile(r"[a-z0-9]+")


@dataclass
class NewStory:
    documents: list[FeedDocument]
    vector: list[float] | None
    follows: int | None = None

    @property
    def lead(self) -> FeedDocument:
        return max(self.documents, key=lambda d: (d.weight, d.sources, d.upvotes, -d.id))


@dataclass
class Grouping:
    joins: dict[int, list[FeedDocument]] = field(default_factory=dict)  # existing story → new documents
    new: list[NewStory] = field(default_factory=list)


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def title_key(title: str) -> str:
    return " ".join(_WORD.findall(title.lower()))


def _unit(vec: Sequence[float]) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32)
    norm = float(np.linalg.norm(arr))
    return arr / norm if norm else arr


def group(documents: Sequence[FeedDocument], vectors: dict[int, list[float]],
          existing: Sequence[tuple[int, str, list[float] | None]]) -> Grouping:
    """Assign new documents to existing stories (id, title, lead vector) or to new stories, in time order."""
    out = Grouping()
    by_title = {title_key(title): sid for sid, title, _ in existing}
    with_vec = [(sid, _unit(v)) for sid, _, v in existing if v is not None]
    old_ids = [sid for sid, _ in with_vec]
    old_matrix = np.stack([v for _, v in with_vec]) if with_vec else None
    new_vecs: list[np.ndarray] = []  # unit vector per out.new story that has one
    new_owner: list[NewStory] = []
    for doc in documents:
        vec = _unit(vectors[doc.id]) if doc.id in vectors else None
        best_existing, best_sim, best_new, best_new_sim = None, 0.0, None, 0.0
        if vec is not None:
            if old_matrix is not None:
                sims = old_matrix @ vec
                i = int(np.argmax(sims))
                best_existing, best_sim = old_ids[i], float(sims[i])
            if new_vecs:
                sims = np.stack(new_vecs) @ vec
                i = int(np.argmax(sims))
                best_new, best_new_sim = new_owner[i], float(sims[i])
        key = title_key(doc.title)
        if best_new is not None and best_new_sim >= max(MERGE_SIMILARITY, best_sim):
            best_new.documents.append(doc)
        elif best_existing is not None and best_sim >= MERGE_SIMILARITY:
            out.joins.setdefault(best_existing, []).append(doc)
        elif key in by_title:
            out.joins.setdefault(by_title[key], []).append(doc)
        elif (twin := next((s for s in out.new if title_key(s.documents[0].title) == key), None)) is not None:
            twin.documents.append(doc)
        else:
            follows = best_existing if best_existing is not None and best_sim >= FOLLOW_SIMILARITY else None
            story = NewStory([doc], vectors.get(doc.id), follows)
            out.new.append(story)
            if vec is not None:
                new_vecs.append(vec)
                new_owner.append(story)
    return out


def _age_hours(when: str | None, now: datetime) -> float:
    if not when:
        return 0.0
    try:
        dt = datetime.fromisoformat(when.replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    return max(0.0, (now - dt.astimezone(UTC)).total_seconds() / 3600)


def score(sig: StorySignals, now: datetime, window_hours: float) -> float:
    """Higher is more important. No AI: coverage, source weight, upvotes, recency."""
    recency = max(0.0, 1.0 - _age_hours(sig.latest, now) / max(window_hours, 1.0))
    return (sig.sources - 1) * 1.0 + sig.weight + 0.3 * math.log1p(sig.upvotes) + recency


def rank(signals: dict[int, StorySignals], now: datetime, window_hours: float,
         boost: dict[int, float] | None = None, n: int = SHORTLIST, per_source: int = PER_SOURCE) -> list[int]:
    """Story IDs, best first (ties: newer story first), at most `per_source` from the same source(s)."""
    boost = boost or {}
    ordered = sorted(signals, key=lambda sid: (-(score(signals[sid], now, window_hours) + boost.get(sid, 0.0)),
                                               -sid))
    picked, held, count = [], [], {}
    for sid in ordered:
        key = signals[sid].source_names
        if count.get(key, 0) < per_source:
            count[key] = count.get(key, 0) + 1
            picked.append(sid)
        else:
            held.append(sid)
    return (picked + held)[:n]  # a quiet day may still need the held ones


# -- trends for `scan week` (Phase 10) ------------------------------------------------------------

# A story joins a trend only if it is this close to EVERY story in it (complete linkage). Measured on a live week
# (2026-12-21, 40 stories, bge-small; median pairwise cosine 0.73): joining by a trend's centre at 0.75 put 34
# stories in one trend; complete linkage at 0.80 gave 9 coherent trends (world models, robot actions, audio…).
TREND_SIMILARITY = 0.80
MAX_TRENDS = 5
TREND_STORIES = 6  # stories kept per trend (its strongest)


def cluster(order: Sequence[int], vectors: dict[int, Sequence[float]],
            threshold: float = TREND_SIMILARITY) -> list[list[int]]:
    """Stories grouped into trends, greedily in `order` (best story first): each story joins the trend whose
    least similar story is still at least `threshold` close (the closest such trend), else starts a trend.
    Stories without a vector stand alone. Trends keep their stories in `order`; trends are listed by their best
    story."""
    groups: list[list[int]] = []
    members: list[list[np.ndarray]] = []
    for sid in order:
        vec = vectors.get(sid)
        if vec is None:
            groups.append([sid])
            members.append([])
            continue
        unit = _unit(vec)
        best, best_sim = None, threshold
        for i, units in enumerate(members):
            if not units:
                continue
            sim = min(float(np.dot(u, unit)) for u in units)
            if sim >= best_sim:
                best, best_sim = i, sim
        if best is None:
            groups.append([sid])
            members.append([unit])
        else:
            groups[best].append(sid)
            members[best].append(unit)
    return groups


def trends(order: Sequence[int], vectors: dict[int, Sequence[float]], *, threshold: float = TREND_SIMILARITY,
           n: int = MAX_TRENDS, per_trend: int = TREND_STORIES) -> tuple[list[list[int]], list[int]]:
    """(trends of two or more stories, strongest first, at most `n`; stories that stand alone). A trend's
    strength is its stories' positions in `order` (earlier is stronger), so three good stories beat one."""
    rank = {sid: i for i, sid in enumerate(order)}
    size = max(len(order), 1)
    groups = cluster(order, vectors, threshold)
    multi = [g for g in groups if len(g) >= 2]
    alone = [g[0] for g in groups if len(g) == 1]
    multi.sort(key=lambda g: (-sum(1 - rank[s] / size for s in g), rank[g[0]]))
    return [g[:per_trend] for g in multi[:n]], alone

"""Phase 5b experiment: a separate verifier ("Stage B") for every candidate prerequisite (PROGRESS.md).

Question: the confirmed view (the model and Tavily research agree) is 0.95 precise but finds only 32 % of
the gold prerequisites, although some source names 78 % of them. Can a second-stage verifier that types each
candidate pair recover recall without losing precision?

- Candidates (Stage A): every concept linked to a gold concept by any source (structure, the model's
  proposal, Tavily research; prerequisite or related, any status), ranked by support and capped at 20 per
  concept: 784 pairs covering 147 of the 196 gold links.
- Stage B: one mid-tier call per ~30 pairs types each pair as unrelated / related peer / direct foundation /
  transitive foundation / implementation of / target is the foundation. Two arms:
  - `notes`: the verifier sees the evidence each source left (the model's reason, the research reason and
    page, Wikidata statements, Wikipedia links) and lists the notes it relied on;
  - `blind`: names and descriptions only, to tell knowledge from evidence-following.
- No Tavily searches: the earlier run's answers are reused (its page text was not saved, only the reasons
  and URLs, which are the notes here).

    VECTORSCOUT_LIVE=1 VECTORSCOUT_EVAL_PROPOSALS=<proposals.json> uv run --env-file .env \
        pytest tests/eval/test_stage_b_eval.py -s

Answers are saved next to the proposals (<proposals>.stage_b.json) and reused, so re-scoring is free. The
answers of the 2026-12-20 run are in tests/eval/runs/2026-12-20/ (set VECTORSCOUT_EVAL_PROPOSALS to its
proposals.json to re-score without any call).

Measured 2026-12-20 (Gemini 3.6 Flash, 54 calls): Stage B with notes P 0.65 R 0.57; blind P 0.68 R 0.53;
both arms agreeing P 0.72 R 0.51, against the confirmed view's P 0.95 R 0.32. On links only one AI source
names, the verifier separates 0.69-precise links (it says direct) from 0.29-precise ones. Not adopted for
the default view (PROGRESS.md, VectorScout_Development_Challenges.md §2.3).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Literal

import pytest
from pydantic import Field

from vectorscout.ai.answers import AnswerSchema
from vectorscout.ai.templates import StyleTemplate

CAP = 20
BATCH = 30
TYPES = ("unrelated", "related_peer", "direct_foundation", "transitive_foundation", "implementation_of",
         "target_is_foundation")
PROPERTIES = {"P279": "is a subclass of", "P31": "is an instance of", "P361": "is part of", "P527": "has part",
              "P144": "is based on", "P2283": "uses", "P1269": "is a facet of", "P1557": "is manifested in",
              "P366": "is used for", "P737": "is influenced by"}


class EdgeType(AnswerSchema):
    item: int = Field(description="The item number from the task.")
    type: Literal[TYPES] = Field(description=(
        "direct_foundation: a learner must understand the candidate before the target, and the target builds on "
        "it directly; transitive_foundation: needed first, but only through other concepts in between; "
        "target_is_foundation: the reverse, the candidate builds on the target; implementation_of: the "
        "candidate is a tool, model or library that implements the target; related_peer: same area, neither "
        "needs the other; unrelated."))
    basis: list[str] = Field(default_factory=list, description="IDs of the notes relied on (for example n2); "
                                                                "empty when no notes were given or none helped.")


class EdgeTypes(AnswerSchema):
    """Candidate prerequisite pairs, typed (Phase 5b Stage B experiment)."""

    items: list[EdgeType] = Field(description="One answer per item, in item order.")


def template(notes: bool) -> StyleTemplate:
    rules = [
        "For each numbered candidate, decide how it relates to its target concept, the way the field is "
        "normally taught. Judge each pair on its own.",
        "direct_foundation only when a learner really needs the candidate to understand the target and the "
        "target builds on it directly (e.g. gradient descent for backpropagation). General fields the target "
        "merely belongs to are transitive_foundation or related_peer, not direct.",
    ]
    if notes:
        rules.append("Each candidate comes with notes from other sources (n1, n2, …). They can be wrong: weigh "
                     "them, do not copy them. List the notes you relied on in basis.")
    return StyleTemplate("edge_type", "mid", "precise", "course designer", 2000, tuple(rules), version=1,
                         evidence_rules=False)


def note_text(kind: str, detail: str, weight: float, url: str | None, pre: str, post: str, label) -> str | None:
    """One stored evidence row in plain words, concept IDs replaced by names; None if it says nothing useful."""
    named = re.sub(r"Q\d+", lambda m: label(m.group(0)), detail)
    if kind.startswith("wikidata_"):
        parts = detail.split()
        if len(parts) == 3:
            return f"Wikidata: {label(parts[0])} {PROPERTIES.get(parts[1], parts[1])} {label(parts[2])}"
        return f"Wikidata: {named}"
    if kind == "wikipedia_lead_link":
        a, _, b = detail.partition(" lead links ")
        return f"Wikipedia: the intro of '{label(a)}' links to '{label(b)}'"
    if kind == "wikipedia_link":
        return None  # a plain article link says little (weight 0.05)
    if kind == "refd":
        if abs(weight) < 0.05:
            return None
        side = "supports" if weight > 0 else "speaks against"
        return f"Wikipedia link overlap (RefD) {side} '{label(pre)}' before '{label(post)}'"
    if kind in ("ai_proposal", "ai_research"):
        if weight < 0:
            return None
        who = "a language model from its own knowledge" if kind == "ai_proposal" else (
            f"a language model reading a web page ({(url or '').split('/')[2] if url and '//' in url else 'web'})")
        if weight >= 1.0:
            why = detail.partition(": ")[2]
            return f"{who}: '{label(pre)}' is a foundation of '{label(post)}' ({why})"
        return f"{who}: {named}"
    if kind == "ai_check":
        return None
    return f"{kind}: {named}"


@pytest.mark.skipif(os.environ.get("VECTORSCOUT_LIVE") != "1" or not os.environ.get("VECTORSCOUT_EVAL_PROPOSALS"),
                    reason="live: about 55 mid-tier calls (two arms of ~27); no Tavily searches")
def test_live_stage_b_verifier(tmp_path):
    rows = stage_b_scored(tmp_path)
    print()
    for name, s in rows.items():
        print(f"{name:58} links {s.predicted:4d} P {s.precision:.2f} R {s.recall:.2f} F1 {s.f1:.2f}")
    assert rows["confirmed view (shipped default)"].precision >= 0.9
    verifier = rows["Stage B notes AND blind: direct"]
    assert verifier.recall > rows["confirmed view (shipped default)"].recall, "the verifier finds more links"
    assert verifier.precision < 0.9, "...but is not precise enough to replace the confirmed rule (measured 0.72)"


def stage_b_scored(home: Path) -> dict:
    from dataclasses import replace

    from test_prerequisite_eval import gold, score

    from vectorscout.ai.client import AIClient
    from vectorscout.config import load_settings
    from vectorscout.knowledge.api import KnowledgeAPI
    from vectorscout.knowledge.graph.store import Proposal
    from vectorscout.storage.db import Database
    from vectorscout.storage.repos import graph as repo

    from conftest import HashingEmbedder

    settings = replace(load_settings(), home=home)
    saved = Path(os.environ["VECTORSCOUT_EVAL_PROPOSALS"])
    research = json.loads(saved.with_suffix(".research.json").read_text(encoding="utf-8"))
    store = saved.with_suffix(".stage_b.json")
    answers = json.loads(store.read_text(encoding="utf-8")) if store.exists() else {"notes": {}, "blind": {}}
    data = json.loads(saved.read_text(encoding="utf-8"))

    db = Database(home / "b.db")
    try:
        kb = KnowledgeAPI(db, HashingEmbedder())
        kb.graph.ensure()
        for c, p in data["proposals"].items():
            kb.graph.apply_proposal(Proposal.from_json(c, p), f"ai:{data['model']}")
        for c, p in research["B"].items():
            if p:
                kb.graph.apply_proposal(Proposal.from_json(c, p), "ai:research", kind="ai_research")
        labels = {k: v for k, v in gold().items() if k in kb.graph.bundle()}
        concepts = kb.concepts

        def label(cid: str) -> str:
            row = concepts.get(cid)
            return row.label if row else cid

        # -- Stage A: candidates with their notes -------------------------------------------------------
        candidates: dict[str, list[tuple[str, list[str]]]] = {}
        for c in sorted(labels):
            rows = db.conn.execute(
                "SELECT * FROM concept_edges WHERE (to_concept = ? OR from_concept = ?) "
                "AND type IN ('prerequisite_of', 'related_to')", (c, c)).fetchall()
            kinds = repo.evidence_kinds(db.conn, [r["id"] for r in rows])
            evidence = repo.evidence(db.conn, [r["id"] for r in rows])
            rank: dict[str, int] = {}
            notes: dict[str, list[str]] = {}
            for r in rows:
                other = r["from_concept"] if r["to_concept"] == c else r["to_concept"]
                if other == c:
                    continue
                k = kinds[r["id"]]
                s = (4 * bool(k & {"ai_proposal", "ai_research"}) + 2 * (r["type"] == "prerequisite_of")
                     + (r["to_concept"] == c) + (r["status"] != "rejected"))
                rank[other] = max(rank.get(other, 0), s)
                for e in evidence[r["id"]]:
                    text = note_text(e.kind, e.detail, e.weight, e.source_url, r["from_concept"], r["to_concept"],
                                     label)
                    if text and text not in notes.setdefault(other, []):
                        notes[other].append(text)
            top = sorted(rank, key=lambda o: (-rank[o], o))[:CAP]
            candidates[c] = [(o, notes.get(o, [])) for o in top]
        pairs = sum(len(v) for v in candidates.values())
        reach = sum(len({o for o, _ in candidates[c]} & labels[c]) for c in labels)
        print(f"\nStage A: {pairs} candidate pairs; {reach} of {sum(map(len, labels.values()))} gold links reachable")

        # -- Stage B: type every pair, two arms ---------------------------------------------------------
        client = AIClient(settings)
        for arm in ("notes", "blind"):
            todo = [(c, o, n) for c, items in candidates.items() for o, n in items
                    if f"{o}>{c}" not in answers[arm]]
            while todo:
                batch, todo = _batch(todo)
                lines = ["Type each candidate's relation to its target."]
                current = None
                note_id = 0
                for n, (c, o, ns) in enumerate(batch, 1):
                    if c != current:
                        row = concepts.get(c)
                        lines.append(f"\nTarget: {row.label} — {row.description or 'no description'}")
                        current = c
                    crow = concepts.get(o)
                    lines.append(f"{n}. Candidate: {crow.label} — {crow.description or 'no description'}")
                    if arm == "notes":
                        for text in ns[:6]:
                            note_id += 1
                            lines.append(f"   n{note_id}: {text}")

                def check(answer: EdgeTypes, size: int = len(batch)) -> list[str]:
                    if sorted(i.item for i in answer.items) != list(range(1, size + 1)):
                        return [f"answer every item 1–{size} exactly once"]
                    return []

                result = client.ask(template(arm == "notes"), EdgeTypes, [], "\n".join(lines), check=check)
                by_item = {i.item: i for i in result.answer.items}
                for n, (c, o, _) in enumerate(batch, 1):
                    answers[arm][f"{o}>{c}"] = {"type": by_item[n].type, "basis": by_item[n].basis}
                answers["model"] = result.model
                store.write_text(json.dumps(answers, indent=1), encoding="utf-8")

        # -- score --------------------------------------------------------------------------------------
        def typed(arm: str, kinds: set[str]) -> set[tuple[str, str]]:
            return {(o, c) for key, a in answers[arm].items() for o, c in [key.split(">")]
                    if c in labels and a["type"] in kinds}

        confirmed = {(e.from_concept, e.to_concept) for c in labels
                     for e in kb.graph.prerequisites(c, 1, confirmed_only=True).edges}
        direct, with_transitive = {"direct_foundation"}, {"direct_foundation", "transitive_foundation"}
        nd, bd = typed("notes", direct), typed("blind", direct)
        out = {
            "confirmed view (shipped default)": confirmed,
            "Stage B with notes: direct": nd,
            "Stage B with notes: direct + transitive": typed("notes", with_transitive),
            "Stage B blind: direct": bd,
            "Stage B blind: direct + transitive": typed("blind", with_transitive),
            "Stage B notes AND blind: direct": nd & bd,
            "confirmed OR (notes AND blind direct)": confirmed | (nd & bd),
            "confirmed OR Stage B with notes direct": confirmed | nd,
        }
        return {name: score(sorted(e), labels) for name, e in out.items()}
    finally:
        db.close()


def _batch(todo):
    """About BATCH pairs, never splitting a target concept's candidates across calls."""
    out, i = [], 0
    while i < len(todo):
        c = todo[i][0]
        group = [t for t in todo[i:] if t[0] == c]
        if out and len(out) + len(group) > BATCH:
            break
        out += group
        i += len(group)
    return out, todo[i:]

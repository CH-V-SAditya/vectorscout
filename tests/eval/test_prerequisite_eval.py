"""Phase 5 evaluation: prerequisite links against hand-labelled gold data (PLAN.md Phase 5 tests).

Gold: tests/eval/gold/prerequisites.json, for each of 54 AI concepts the
bundled concepts a learner should know first. Scored on the bundled evidence
(data/graph.json.gz), offline, each source alone and combined:

- "accepted" counts the links shown without any AI call;
- "+ pending" assumes every uncertain link the AI is asked about is accepted
  (an upper bound on what the AI check can add; its precision is a lower bound);
- "within 2" compares everything up to two links below a concept, the way
  `foundation` shows it.

Print the full table with:  uv run python tests/eval/test_prerequisite_eval.py
"""

from __future__ import annotations

import json
import os
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path

import pytest

from vectorscout.knowledge.graph import candidates, scoring

GOLD = Path(__file__).parent / "gold" / "prerequisites.json"
WIKIDATA = {"wikidata_subclass", "wikidata_instance", "wikidata_part_of", "wikidata_based_on", "wikidata_uses",
            "wikidata_facet"}
VARIANTS: dict[str, set[str] | None] = {
    "Wikidata statements": WIKIDATA,
    "Wikipedia lead links": {"wikipedia_lead_link"},
    "RefD": {"refd"},
    "combined": None,
}


@dataclass
class Score:
    predicted: int
    gold: int
    hits: int

    @property
    def precision(self) -> float:
        return self.hits / self.predicted if self.predicted else 0.0

    @property
    def recall(self) -> float:
        return self.hits / self.gold if self.gold else 0.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if p + r else 0.0


def url(concept_id: str, kind: str) -> str:
    return f"https://{kind}.example/{concept_id}"


def gold() -> dict[str, set[str]]:
    data = json.loads(GOLD.read_text(encoding="utf-8"))
    return {c["id"]: {p["id"] for p in c["prerequisites"]} for c in data["concepts"]}


def predict(evidence, kinds: set[str] | None, statuses: set[str]) -> list[tuple[str, str]]:
    if kinds is None:
        edges = scoring.build_edges(evidence, url)
        return [(e.from_concept, e.to_concept) for e in edges
                if e.type == "prerequisite_of" and e.status in statuses]
    out = []
    index = scoring.linked_by(evidence)
    for a, b in candidates.pairs(evidence):
        s = scoring.score_pair(evidence[a], evidence[b], evidence, url, kinds, index)
        if s is not None and s.status in statuses:
            out.append((s.pre, s.post))
    return out


def within(edges: list[tuple[str, str]], target: str, depth: int) -> set[str]:
    pred: dict[str, set[str]] = defaultdict(set)
    for pre, post in edges:
        pred[post].add(pre)
    seen, queue = {target: 0}, deque([target])
    while queue:
        node = queue.popleft()
        if seen[node] < depth:
            for p in pred[node]:
                if p not in seen:
                    seen[p] = seen[node] + 1
                    queue.append(p)
    return set(seen) - {target}


def score(edges: list[tuple[str, str]], labels: dict[str, set[str]], depth: int = 1) -> Score:
    total = Score(0, 0, 0)
    for concept, wanted in labels.items():
        found = within(edges, concept, depth)
        total.predicted += len(found)
        total.gold += len(wanted)
        total.hits += len(found & wanted)
    return total


def evaluate() -> dict[tuple[str, str], Score]:
    _, evidence = candidates.load_bundle()
    labels = {k: v for k, v in gold().items() if k in evidence}
    out = {}
    for name, kinds in VARIANTS.items():
        accepted = predict(evidence, kinds, {"accepted"})
        both = predict(evidence, kinds, {"accepted", "pending"})
        out[(name, "accepted")] = score(accepted, labels)
        out[(name, "+ pending")] = score(both, labels)
        out[(name, "within 2")] = score(accepted, labels, depth=2)
    return out


@pytest.fixture(scope="module")
def results():
    return evaluate()


# Gold concepts with no English Wikipedia article of their own in the dictionary (self-attention, parameter-
# efficient fine-tuning, DPO, chain-of-thought prompting): no evidence exists for them, so they are not scored.
NO_ARTICLE = {"Q113364820", "Q135306075", "Q139833558", "Q135305651"}


def test_gold_set_covers_known_concepts():
    _, evidence = candidates.load_bundle()
    labels = gold()
    missing = {k for k in labels if k not in evidence}
    assert missing == NO_ARTICLE
    assert len(labels) - len(missing) >= 40


def test_combined_beats_every_single_source(results):
    combined = results[("combined", "+ pending")].f1
    for name in VARIANTS:
        if name != "combined":
            assert combined >= results[(name, "+ pending")].f1, name


def test_accepted_links_are_precise(results):
    accepted = results[("combined", "accepted")]
    assert accepted.precision >= 0.6, f"precision {accepted.precision:.2f}"
    assert accepted.recall >= 0.1, f"recall {accepted.recall:.2f}"


def test_the_ai_check_has_enough_to_work_with(results):
    assert results[("combined", "+ pending")].recall >= 0.4


if __name__ == "__main__":
    rows = evaluate()
    print(f"{'source':24} {'links':12} {'shown':>6} {'gold':>5} {'hits':>5} {'P':>6} {'R':>6} {'F1':>6}")
    for (name, kind), s in rows.items():
        print(f"{name:24} {kind:12} {s.predicted:6d} {s.gold:5d} {s.hits:5d} {s.precision:6.2f} {s.recall:6.2f} "
              f"{s.f1:6.2f}")


@pytest.mark.skipif(os.environ.get("VECTORSCOUT_LIVE") != "1",
                    reason="live: the AI check on every uncertain link of the gold concepts (~15 mid-tier calls)")
def test_live_ai_check_raises_precision(tmp_path):
    accepted, checked = ai_checked(tmp_path)
    print(f"\nbefore the AI check: P {accepted.precision:.2f} R {accepted.recall:.2f}; "
          f"after: P {checked.precision:.2f} R {checked.recall:.2f}")
    # Measured 2026-12-20 on the mid tier (Gemini Flash): P 0.68 R 0.13 before, P 0.39 R 0.45 after. Most links
    # the model adds beyond the gold set are reasonable ("deep learning" before "transformer"); see PROGRESS.md.
    assert checked.recall >= accepted.recall + 0.15 and checked.precision >= 0.35


def ai_checked(home: Path) -> tuple[Score, Score]:
    """Install the bundled graph, ask the configured AI about every uncertain direct link of the gold
    concepts, and score the accepted links before and after."""
    from dataclasses import replace

    from vectorscout.ai.client import AIClient
    from vectorscout.config import load_settings
    from vectorscout.knowledge.api import KnowledgeAPI
    from vectorscout.storage.db import Database
    from vectorscout.storage.repos import graph as repo
    from vectorscout.workflows.graph import CHECK_BATCH, GraphWorkflow

    from conftest import HashingEmbedder

    settings = replace(load_settings(), home=home)
    db = Database(home / "v.db")
    try:
        kb = KnowledgeAPI(db, HashingEmbedder())
        kb.graph.ensure()
        labels = {k: v for k, v in gold().items() if k in kb.graph.bundle()}

        def shown() -> list[tuple[str, str]]:
            return [(e.from_concept, e.to_concept) for e in repo.edges_of_type(db.conn, "prerequisite_of")]

        before = score(shown(), labels)
        flow = GraphWorkflow(kb, None, AIClient(settings))
        pairs = {p.edge_id: p for c in labels for p in kb.graph.pending_pairs(c, depth=1)}
        todo = list(pairs.values())
        answers_all: dict[int, str | None] = {}
        for start in range(0, len(todo), CHECK_BATCH):
            batch = todo[start:start + CHECK_BATCH]
            answers, model = flow.decide(batch)
            answers_all.update(answers)
            for pair in batch:
                kb.graph.apply_check(pair, answers[pair.edge_id], model)
        print(f"\n{len(todo)} uncertain links checked in {(len(todo) + CHECK_BATCH - 1) // CHECK_BATCH} calls")
        dump = os.environ.get("VECTORSCOUT_EVAL_DUMP")
        if dump:  # every AI answer with the gold label, for reading by hand
            ids = {c for p in todo for c in (p.pre.id, p.post.id)}
            names = {r.id: r.label for r in kb.concepts.get_many(ids).values()}
            rows = [{"a": names[p.pre.id], "b": names[p.post.id], "post_is_gold": p.post.id in labels,
                     "first": names.get(answers_all.get(p.edge_id)) if answers_all.get(p.edge_id) else None,
                     "gold": (p.pre.id in labels.get(p.post.id, ())) or (p.post.id in labels.get(p.pre.id, ()))}
                    for p in todo]
            Path(dump).write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
        return before, score(shown(), labels)
    finally:
        db.close()

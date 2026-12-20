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
RELATED = Path(__file__).parent / "gold" / "related.json"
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


def gold_related() -> dict[str, set[str]]:
    """Phase 5b: concepts a learner exploring each concept should also see (not its prerequisites)."""
    data = json.loads(RELATED.read_text(encoding="utf-8"))
    return {c["id"]: {r["id"] for r in c["related"]} for c in data["concepts"]}


def related_score(neighbours, labels: dict[str, set[str]]) -> Score:
    """`neighbours(concept)` → the concepts shown as related (what `jargon` lists: related links and the concepts
    that build on it)."""
    total = Score(0, 0, 0)
    for concept, wanted in labels.items():
        found = set(neighbours(concept)) - {concept}
        total.predicted += len(found)
        total.gold += len(wanted)
        total.hits += len(found & wanted)
    return total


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


def structural_related() -> Score:
    _, evidence = candidates.load_bundle()
    edges = scoring.build_edges(evidence, url)
    near: dict[str, set[str]] = defaultdict(set)
    for e in edges:
        if e.type == "related_to":
            near[e.from_concept].add(e.to_concept)
            near[e.to_concept].add(e.from_concept)
        elif e.type == "prerequisite_of" and e.status == "accepted":
            near[e.from_concept].add(e.to_concept)  # builds on it
    return related_score(lambda c: near[c], gold_related())


def test_related_gold_set_is_bundled_and_disjoint_from_prerequisites():
    _, evidence = candidates.load_bundle()
    pre, rel = gold(), gold_related()
    assert len(rel) >= 30 and all(c in evidence and r <= set(evidence) for c, r in rel.items())
    assert all(not (r & pre.get(c, set())) for c, r in rel.items())


def test_structural_related_links_are_few_and_better_than_every_mutual_link():
    s = structural_related()
    # Measured 2026-12-20: every mutual link P 0.05 R 0.63; each concept's two closest by WLM P 0.25 R 0.20.
    assert s.precision >= 0.2 and s.predicted <= 10 * len(gold_related()), (s.precision, s.predicted)


if __name__ == "__main__":
    s = structural_related()
    print(f"related, structure only: shown {s.predicted} hits {s.hits} P {s.precision:.2f} R {s.recall:.2f}")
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


# -- Phase 5b: AI-proposed links (live) ------------------------------------------------------------


@pytest.mark.skipif(os.environ.get("VECTORSCOUT_LIVE") != "1",
                    reason="live: proposals for the gold concepts (~9 mid-tier calls; the check too with EVAL_CHECK=1)")
def test_live_proposals_raise_recall(tmp_path):
    rows = proposals_scored(tmp_path)
    for name, s in rows.items():
        print(f"{name:34} shown {s.predicted:4d} hits {s.hits:4d} P {s.precision:.2f} R {s.recall:.2f} F1 {s.f1:.2f}")
    # Measured 2026-12-20 (Gemini 3.6 Flash, mid tier): structure P 0.68 R 0.13; proposals alone P 0.76 R 0.49;
    # structure + proposals P 0.70 R 0.48; the check on top of that P 0.43 R 0.59, so the workflow skips the
    # check for proposed concepts (PROGRESS.md).
    shipped = rows["structure + proposals"]
    assert shipped.recall >= rows["structure (accepted)"].recall + 0.25 and shipped.precision >= 0.6
    related = rows["related: structure + proposals"]
    assert related.precision >= 0.4 and related.recall >= structural_related().recall


def proposals_scored(home: Path) -> dict[str, Score]:
    """Propose links for every gold concept (or reuse the answers saved in VECTORSCOUT_EVAL_PROPOSALS), combine
    them with the installed graph, then run the check; score each stage on direct prerequisites."""
    from dataclasses import replace

    from vectorscout.ai.client import AIClient
    from vectorscout.config import load_settings
    from vectorscout.knowledge.api import KnowledgeAPI
    from vectorscout.knowledge.graph.store import Proposal
    from vectorscout.storage.db import Database
    from vectorscout.storage.repos import graph as repo
    from vectorscout.workflows.graph import CHECK_BATCH, PROPOSE_BATCH, GraphWorkflow

    from conftest import HashingEmbedder

    settings = replace(load_settings(), home=home)
    db = Database(home / "v.db")
    try:
        kb = KnowledgeAPI(db, HashingEmbedder())
        kb.graph.ensure()
        labels = {k: v for k, v in gold().items() if k in kb.graph.bundle()}
        flow = GraphWorkflow(kb, None, AIClient(settings))

        def shown() -> list[tuple[str, str]]:
            return [(e.from_concept, e.to_concept) for e in repo.edges_of_type(db.conn, "prerequisite_of")]

        out = {"structure (accepted)": score(shown(), labels)}
        saved = os.environ.get("VECTORSCOUT_EVAL_PROPOSALS")
        if saved and Path(saved).exists():
            data = json.loads(Path(saved).read_text(encoding="utf-8"))
            props = [Proposal.from_json(cid, p) for cid, p in data["proposals"].items()]
            model = data["model"]
        else:
            ids = sorted(labels)
            props, model = [], ""
            for start in range(0, len(ids), PROPOSE_BATCH):
                batch, model = flow.propose(ids[start:start + PROPOSE_BATCH])
                props += batch
            if saved:
                Path(saved).write_text(json.dumps({"model": model, "proposals": {
                    p.concept_id: p.to_json() for p in props}}, indent=1), encoding="utf-8")
        alone = [(f, p.concept_id) for p in props for f, _, _ in p.foundations]
        out["proposals alone"] = score(alone, labels)
        unknown = sum(not p.known for p in props)
        unresolved = sum(len(p.unresolved) for p in props)
        print(f"\n{len(props)} concepts proposed with {model}; {unknown} unknown; {unresolved} names unresolved")
        structural = set(shown())
        for p in props:
            flow.graph.apply_proposal(p, f"ai:{model}")
        out["structure + proposals"] = score(shown(), labels)
        related_labels = gold_related()
        out["related: structure + proposals"] = related_score(lambda c: kb.graph.relations(c)["related"],
                                                              related_labels)
        new = [(a, b) for a, b in shown() if (a, b) not in structural]
        hits = sum(a in labels.get(b, ()) for a, b in new if b in labels)
        print(f"links only the model named: {len(new)}, of which in the gold set: {hits}")
        if os.environ.get("VECTORSCOUT_EVAL_CHECK") != "1":  # the comparison with the check costs ~15 calls
            return out
        pairs = {pp.edge_id: pp for c in labels for pp in kb.graph.pending_pairs(c, depth=1)}
        todo = list(pairs.values())
        for start in range(0, len(todo), CHECK_BATCH):
            batch = todo[start:start + CHECK_BATCH]
            answers, check_model = flow.decide(batch)
            for pair in batch:
                kb.graph.apply_check(pair, answers[pair.edge_id], check_model)
        print(f"{len(todo)} uncertain links checked")
        out["+ the check as well (not shipped)"] = score(shown(), labels)
        return out
    finally:
        db.close()


# -- Phase 5b: the research graph and Wikipedia (live; PLAN.md Phase 5b step 4, setups A–D) ---------------


@pytest.mark.skipif(os.environ.get("VECTORSCOUT_LIVE") != "1" or not os.environ.get("VECTORSCOUT_EVAL_PROPOSALS"),
                    reason="live: the research graph on every gold concept, twice (≤ 200 Tavily credits and "
                           "≤ 200 mid-tier calls; reuses saved proposals and answers)")
def test_live_research_setups(tmp_path):
    rows = research_scored(tmp_path)
    print()
    for name, (pre, rel) in rows.items():
        print(f"{name:46} P {pre.precision:.2f} R {pre.recall:.2f} F1 {pre.f1:.2f} | related "
              f"P {rel.precision:.2f} R {rel.recall:.2f} F1 {rel.f1:.2f}")
    # Measured 2026-12-20 (Gemini 3.6 Flash, Tavily basic; 109 searches, 109 calls): A P 0.71 R 0.54 F1 0.61;
    # B P 0.60 R 0.62 F1 0.61; C P 0.59 R 0.62 F1 0.60; D P 0.61 R 0.61 F1 0.61. Tavily did not raise precision,
    # so Wikipedia stays and known concepts are not researched (PLAN.md Phase 5b step 4).
    assert all(pre.predicted for pre, _ in rows.values())
    shipped, tavily_only = rows["A. structure + proposals (shipped)"][0], rows["C. A + research, Tavily only"][0]
    assert tavily_only.recall >= shipped.recall, "research adds links"
    # The default view (PLAN.md Phase 5b step 6), measured 2026-12-20 through the store: P 0.95 R 0.32.
    default = rows["confirmed view (default): B, model AND research"][0]
    assert default.precision >= 0.9 and default.recall >= 0.25


def research_scored(home: Path) -> dict[str, tuple[Score, Score]]:
    """Setups A–D on direct prerequisites and related concepts. Research answers are saved next to the proposals
    (VECTORSCOUT_EVAL_RESEARCH, default: <proposals>.research.json) and reused, so a rerun is free."""
    import time
    from dataclasses import replace

    from vectorscout.ai.client import AIClient
    from vectorscout.config import load_settings
    from vectorscout.fetch.http import HttpClient
    from vectorscout.fetch.limiter import HostLimiter
    from vectorscout.fetch.pipeline import FetchPipeline, limit_intervals
    from vectorscout.knowledge.api import KnowledgeAPI
    from vectorscout.knowledge.graph.store import Proposal
    from vectorscout.knowledge.retrieval import Evidence
    from vectorscout.storage.db import Database
    from vectorscout.storage.repos import graph as repo
    from vectorscout.storage.repos.documents import DocumentRow
    from vectorscout.workflows.concept_research import ResearchGraph
    from vectorscout.workflows.graph import GraphWorkflow

    from conftest import HashingEmbedder

    settings = replace(load_settings(), home=home)
    saved = Path(os.environ["VECTORSCOUT_EVAL_PROPOSALS"])
    store = Path(os.environ.get("VECTORSCOUT_EVAL_RESEARCH") or saved.with_suffix(".research.json"))
    data = json.loads(saved.read_text(encoding="utf-8"))
    proposals = [Proposal.from_json(cid, p) for cid, p in data["proposals"].items()]
    research = json.loads(store.read_text(encoding="utf-8")) if store.exists() else {"B": {}, "C": {}, "cost": {}}
    labels = {k: v for k, v in gold().items()}
    related_labels = gold_related()

    def fresh(name: str):
        db = Database(home / f"{name}.db")
        kb = KnowledgeAPI(db, HashingEmbedder())
        kb.graph.ensure()
        return db, kb

    # -- research every gold concept twice (B: Wikipedia lead, search without Wikipedia; C: search only) --
    db, kb = fresh("research")
    try:
        labels = {k: v for k, v in labels.items() if k in kb.graph.bundle()}
        limiter = HostLimiter(db.path, intervals=limit_intervals(None, settings.contact))
        pipe = FetchPipeline(HttpClient(limiter, contact=settings.contact), db, tavily_api_key=settings.tavily_api_key)
        flow = GraphWorkflow(kb, pipe, AIClient(settings))
        for cid in sorted(labels):
            row = kb.concepts.get(cid)
            for setup, lead in (("B", True), ("C", False)):
                if cid in research[setup]:
                    continue
                base = []
                if lead and row.wikipedia_url:
                    title = row.wikipedia_url.rsplit("/", 1)[1].replace("_", " ")
                    intro = pipe.wikipedia_intro(title)
                    if intro:
                        doc = DocumentRow(-1, "encyclopedia", f"{title} (Wikipedia)", row.wikipedia_url,
                                          "Wikipedia", [], None, None, {})
                        base = [Evidence(doc, -1, intro, 0.0, True)]
                start = time.perf_counter()
                result = ResearchGraph(flow.ai, pipe, flow._resolve, exclude_wikipedia=lead).run(
                    cid, row.label, row.description, base)
                assert not result.problems, result.problems
                research[setup][cid] = result.proposal.to_json() if result.proposal else None
                cost = research["cost"].setdefault(setup, {"searches": 0, "calls": 0, "seconds": 0.0})
                cost["searches"] += result.searches
                cost["calls"] += result.calls
                cost["seconds"] += time.perf_counter() - start
                store.write_text(json.dumps(research, indent=1), encoding="utf-8")
        pipe.close()
    finally:
        db.close()
    print(f"\nresearch cost: {research['cost']}")

    def researched(setup: str) -> list[Proposal]:
        return [Proposal.from_json(c, p) for c, p in research[setup].items() if p and c in labels]

    def graph_setup(name: str, extra: list[Proposal], confirmed: bool = False) -> tuple[Score, Score]:
        db, kb = fresh(name)
        try:
            for p in proposals:
                kb.graph.apply_proposal(p, f"ai:{data['model']}")
            for p in extra:
                kb.graph.apply_proposal(p, "ai:research", kind="ai_research")
            if confirmed:  # what `foundation` shows by default: the store's confirmed-only view
                shown = [(e.from_concept, e.to_concept) for c in labels
                         for e in kb.graph.prerequisites(c, 1, confirmed_only=True).edges]
            else:
                shown = [(e.from_concept, e.to_concept) for e in repo.edges_of_type(db.conn, "prerequisite_of")]
            return score(shown, labels), related_score(lambda c: kb.graph.relations(c)["related"], related_labels)
        finally:
            db.close()

    def without_structure(sets: list[list[Proposal]]) -> tuple[Score, Score]:
        edges = {(f, p.concept_id) for ps in sets for p in ps for f, *_ in p.foundations}
        rel: dict[str, set[str]] = defaultdict(set)
        for ps in sets:
            for p in ps:
                for r, *_ in p.related:
                    rel[p.concept_id].add(r)
                    rel[r].add(p.concept_id)
        for pre, post in edges:
            rel[pre].add(post)  # what `jargon` lists: related links and the concepts that build on it
        return score(sorted(edges), labels), related_score(lambda c: rel[c], related_labels)

    return {
        "A. structure + proposals (shipped)": graph_setup("A", []),
        "B. A + research with the Wikipedia lead": graph_setup("B", researched("B")),
        "C. A + research, Tavily only": graph_setup("C", researched("C")),
        "D. proposals + research, Tavily only, no structure": without_structure([proposals, researched("C")]),
        "confirmed view (default): B, model AND research": graph_setup("B2", researched("B"), confirmed=True),
        "(research alone, Tavily only)": without_structure([researched("C")]),
        "(research alone, with the Wikipedia lead)": without_structure([researched("B")]),
    }

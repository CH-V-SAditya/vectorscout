"""Live smoke test, run only on demand (PLAN.md §8): real arXiv, Semantic Scholar, embedding model and AI provider.

    VECTORSCOUT_LIVE=1 uv run pytest tests/api/test_live.py -s

It sends one arXiv request and one Semantic Scholar request through the same
rate limiter the app uses, loads the real embedding model (downloaded once,
about 70 MB), and makes one small-model call with the provider chosen in .env
(VECTORSCOUT_AI_PROVIDER, Gemini by default) if its key is set: about 3,000
input tokens on the small tier, a fraction of a cent or free-tier quota.
"""

from __future__ import annotations

import os
import time

import pytest

from vectorscout.config import load_settings
from vectorscout.rendering.citations import citation_problems, uncited_sentences
from vectorscout.rendering.model import ItemList, Note, Paragraph

pytestmark = pytest.mark.skipif(os.environ.get("VECTORSCOUT_LIVE") != "1",
                                reason="live test: set VECTORSCOUT_LIVE=1 to run")


def test_live_search(tmp_path):
    from dataclasses import replace

    from vectorscout.shell.app import Shell
    from vectorscout.shell.ui import ScriptedUI

    from conftest import make_console

    real = load_settings()
    settings = replace(real, home=tmp_path)  # same provider, keys and models; a throwaway database
    print(f"provider {settings.ai_provider}, models {settings.small_model} / {settings.mid_model}")
    # The model goes where the app keeps it, so it is downloaded only once.
    models = real.models_dir  # the app downloads here on first search anyway; keep it for later
    console, buffer = make_console(width=140)
    shell = Shell(settings, console, ui=ScriptedUI(), plain=True)
    from vectorscout.knowledge.embeddings import FastEmbedder

    shell._embedder = FastEmbedder(models)
    try:
        shell.handle("path create live")
        start = time.perf_counter()
        step = shell.handle('search "speculative decoding"').steps[0]
        cold = time.perf_counter() - start
        start = time.perf_counter()
        shell.handle('search "speculative decoding"')
        warm = time.perf_counter() - start
    finally:
        shell.close()
    out = step.output
    print(buffer.getvalue())
    print(f"\ncold {cold:.2f}s (includes model load), warm {warm:.2f}s")
    assert step.status == "ok", step.message
    assert next(b for b in out.blocks if isinstance(b, ItemList)).items, "papers were found"
    assert citation_problems(out) == []
    activity = " ".join(n.text for n in out.blocks if isinstance(n, Note))
    assert "concepts recognised" in activity, "Phase 3: concepts are linked in the stored papers"
    summary = [b.text for b in out.blocks if isinstance(b, Paragraph)]
    if summary:
        assert uncited_sentences(summary[0]) == []
    else:
        print("No summary:", [n.text for n in out.blocks if isinstance(n, Note)])
        assert not settings.has_api_key, "a key is set, so the summary should have been written"


def test_live_scan(tmp_path):
    """Real feeds (the nine default sources and their robots.txt), real embedding model, one small AI call."""
    from dataclasses import replace

    from vectorscout.knowledge.embeddings import FastEmbedder
    from vectorscout.shell.app import Shell
    from vectorscout.shell.ui import ScriptedUI

    from conftest import make_console

    real = load_settings()
    settings = replace(real, home=tmp_path)
    console, buffer = make_console(width=140)
    shell = Shell(settings, console, ui=ScriptedUI(), plain=True)
    shell._embedder = FastEmbedder(real.models_dir)
    try:
        start = time.perf_counter()
        step = shell.handle("scan").steps[0]
        cold = time.perf_counter() - start
        start = time.perf_counter()
        shell.handle("scan")
        warm = time.perf_counter() - start
        vectors = shell.db.conn.execute("SELECT count(*) FROM chunk_vectors").fetchone()[0]
        docs = shell.db.conn.execute("SELECT count(*) FROM documents").fetchone()[0]
    finally:
        shell.close()
    print(buffer.getvalue())
    print(f"\ncold {cold:.2f}s, warm {warm:.2f}s; {docs} documents stored, {vectors} chunks embedded")
    assert step.status == "ok", step.message
    out = step.output
    items = [b for b in out.blocks if isinstance(b, ItemList)]
    assert items and 1 <= len(items[0].items) <= 5
    assert all(s.url.startswith("http") and s.date for s in out.sources)


def test_live_graph(tmp_path):
    """The bundled graph, one live build (KAN, taken out of the bundle: two Wikimedia requests), and a few
    mid-tier AI calls that check the uncertain links near KAN and near "transformer" (about 1,100 input
    and 320 output tokens per 20 links)."""
    from dataclasses import replace

    from vectorscout.ai.client import AIClient
    from vectorscout.fetch.http import HttpClient
    from vectorscout.fetch.limiter import HostLimiter
    from vectorscout.fetch.pipeline import FetchPipeline, limit_intervals
    from vectorscout.knowledge.api import KnowledgeAPI
    from vectorscout.knowledge.graph import candidates
    from vectorscout.storage.db import Database
    from vectorscout.workflows.graph import GraphWorkflow

    from conftest import HashingEmbedder

    settings = replace(load_settings(), home=tmp_path)
    kan = "Q136697096"
    version, evidence = candidates.load_bundle()
    evidence.pop(kan)
    original = candidates.load_bundle
    candidates.load_bundle = lambda: (version, evidence)
    db = Database(tmp_path / "v.db")
    try:
        limiter = HostLimiter(db.path, intervals=limit_intervals(None, settings.contact))
        pipe = FetchPipeline(HttpClient(limiter, contact=settings.contact), db)
        flow = GraphWorkflow(KnowledgeAPI(db, HashingEmbedder()), pipe, AIClient(settings))
        start = time.perf_counter()
        built = flow.prerequisites(kan)
        live = time.perf_counter() - start
        start = time.perf_counter()
        checked = flow.prerequisites("Q85810444")  # transformer
        check = time.perf_counter() - start
        runs = [checked]
        while runs[-1].checked and len(runs) < 4:  # leftovers continue on the next use
            runs.append(flow.prerequisites("Q85810444"))
        start = time.perf_counter()
        again = flow.prerequisites("Q85810444")
        cached = time.perf_counter() - start
        asked = db.conn.execute("SELECT count(*) FROM ai_decisions WHERE kind = 'prerequisite_check'").fetchone()[0]
        pipe.close()
    finally:
        candidates.load_bundle = original
        db.close()
    names = lambda g: [g.concepts[c].label for c in g.order]  # noqa: E731
    print(f"\nKAN built online in {live:.1f}s: {built.links_added} links; order {names(built.graph)}")
    print(f"transformer: {[r.checked for r in runs]} links checked per run (first {check:.1f}s); "
          f"{asked} questions stored; order {names(again.graph)}")
    print(f"cached read {cached * 1000:.0f} ms; problems {built.problems + checked.problems}")
    assert built.built_online and built.graph.edges
    assert checked.checked > 0 and again.checked == 0, "settled; nothing asked twice"
    assert asked == sum(r.checked for r in runs) + built.checked
    assert checked.graph.order[-1] == "Q85810444"

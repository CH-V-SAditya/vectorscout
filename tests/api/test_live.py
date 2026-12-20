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

"""Latency budgets from PLAN.md §10 for the phases built so far (0–5)."""

import os
import subprocess
import sys
import time

import httpx
import pytest

from vectorscout.commands.catalog import build_registry
from vectorscout.commands.help import _overview
from vectorscout.rendering.render import Renderer
from vectorscout.syntax import parse_line

from conftest import FakeWeb, feed_web, make_console, recording

pytestmark = pytest.mark.latency


def mean_seconds(benchmark, fn, runs: int = 50) -> float:
    """Mean from pytest-benchmark, or a direct measurement when benchmarking is disabled."""
    benchmark(fn)
    if benchmark.stats:
        return benchmark.stats["mean"]
    start = time.perf_counter()
    for _ in range(runs):
        fn()
    return (time.perf_counter() - start) / runs


def test_parse_is_fast(benchmark):
    line = 'foundation "transformers" > learn [*] > doc "Transformer foundations" ; scan > deep > [2]'
    assert mean_seconds(benchmark, lambda: parse_line(line)) < 0.001  # well under 1 ms


def test_help_renders_under_100ms(benchmark):
    registry = build_registry()

    def render():
        console, _ = make_console()
        Renderer(console).render(_overview(registry).finalize())

    assert mean_seconds(benchmark, render) < 0.1


def test_one_shot_start_to_finish_under_one_second(tmp_path):
    """Process start → help printed → exit, measured from outside (best of 3)."""
    env = {**os.environ, "VECTORSCOUT_HOME": str(tmp_path), "PYTHONIOENCODING": "utf-8"}
    timings = []
    for _ in range(3):
        start = time.perf_counter()
        proc = subprocess.run([sys.executable, "-m", "vectorscout", "--plain", "-c", "help"],
                              capture_output=True, env=env, timeout=30)
        timings.append(time.perf_counter() - start)
        assert proc.returncode == 0, proc.stderr.decode(errors="replace")
    assert min(timings) < 1.0, f"best start-up {min(timings):.2f}s"


@pytest.fixture
def busy_shell(shell_factory):
    """A shell with 20 paths, 10 sessions and 200 recorded entries."""
    shell, buffer, _ = shell_factory()
    for i in range(20):
        shell.handle(f"path create p{i}")
    for i in range(10):
        shell.handle(f"session new s{i}")
        for j in range(20):
            shell.handle(f'learn "topic {i}-{j}"')
    return shell, buffer


@pytest.mark.parametrize("line", ["switch p3", "path list", "session list all", "session show", 'recall all "topic 3"'])
def test_workspace_commands_under_100ms(benchmark, busy_shell, line):
    shell, buffer = busy_shell

    def run():
        buffer.seek(0)
        buffer.truncate()
        shell.handle(line)

    assert mean_seconds(benchmark, run, runs=20) < 0.1


# -- Phase 2: search ----------------------------------------------------------------
# The network and the model are faked, so these measure VectorScout's own work:
# parsing, deduplication, chunking, storing, retrieval over a large library,
# prompt building, validation and rendering. Real network time is reported by
# the live smoke test (tests/api/test_live.py).


@pytest.fixture
def library_shell(search_shell):
    """A path holding 600 stored papers, so retrieval runs against a realistic library."""
    from vectorscout.fetch.adapters.base import SourceDocument
    from vectorscout.knowledge.api import KnowledgeAPI
    from vectorscout.storage.repos import paths

    from conftest import HashingEmbedder

    shell, buffer = search_shell()
    shell.handle("path create big")
    pid = paths.get_active(shell.db.conn, "big").id
    topics = ["quantization", "retrieval", "attention", "diffusion", "agents", "pruning", "distillation", "rlhf"]
    docs = [SourceDocument(kind="paper", title=f"{topics[i % 8].title()} study {i}",
                           url=f"https://arxiv.org/abs/2301.{i:05d}", publisher="arXiv",
                           abstract=f"We study {topics[i % 8]} and {topics[(i + 3) % 8]} in large models. " * 8,
                           identifiers=[("arxiv", f"2301.{i:05d}")]) for i in range(600)]
    KnowledgeAPI(shell.db, HashingEmbedder()).store_documents(docs, pid, "test")
    return shell, buffer


def test_cold_search_overhead_is_far_under_budget(library_shell, web):
    """Cold: both providers asked (faked), new papers stored and embedded, one summary. Budget 6 s."""
    shell, _ = library_shell
    start = time.perf_counter()
    step = shell.handle('search "quantization"').steps[0]
    elapsed = time.perf_counter() - start
    assert step.status == "ok" and len(web.requests) == 2
    assert elapsed < 1.5, f"cold search overhead {elapsed:.2f}s"


def test_warm_search_under_1s(library_shell, web, benchmark):
    """Warm: the query was answered today, so no request; retrieval + summary over 600 papers. Budget 1 s."""
    shell, _ = library_shell
    shell.handle('search "quantization"')
    before = len(web.requests)
    mean = mean_seconds(benchmark, lambda: shell.handle('search "quantization"'), runs=10)
    assert len(web.requests) == before
    assert mean < 0.5, f"warm search {mean * 1000:.0f} ms"


# -- Phase 3: concept linking ---------------------------------------------------------------

ABSTRACTS = [
    "We propose retrieval-augmented generation (RAG) for a large language model, using dense retrieval with "
    "word embeddings and a transformer reranker; attention over retrieved passages reduces hallucination.",
    "A convolutional neural network with batch normalization and dropout is trained by stochastic gradient "
    "descent; backpropagation through residual connections avoids the vanishing gradient problem.",
    "We study reinforcement learning from human feedback with proximal policy optimization and a reward model, "
    "comparing direct preference optimization on instruction-following benchmarks.",
    "Low-Rank Adaptation (LoRA) and quantization shrink fine-tuning cost; knowledge distillation transfers a "
    "teacher model's behaviour into a small language model for edge inference.",
]


@pytest.fixture
def linking_library(tmp_path):
    from vectorscout.fetch.adapters.base import SourceDocument
    from vectorscout.knowledge.api import KnowledgeAPI
    from vectorscout.storage.db import Database
    from vectorscout.storage.repos import paths

    from conftest import HashingEmbedder

    db = Database(tmp_path / "v.db")
    kb = KnowledgeAPI(db, HashingEmbedder())
    pid = paths.create(db.conn, "lib").id
    docs = [SourceDocument(kind="paper", title=f"Study {i}", url=f"https://arxiv.org/abs/2302.{i:05d}",
                           publisher="arXiv", abstract=ABSTRACTS[i % 4] + f" Variant {i} (Mixture of Depths, MoD).",
                           identifiers=[("arxiv", f"2302.{i:05d}")]) for i in range(200)]
    ids = kb.store_documents(docs, pid, "test").ids
    kb.concepts.dictionary()  # the seed and the matcher are built once per process, before any timing
    yield kb, ids
    db.close()


def test_linking_takes_a_few_milliseconds_per_document(linking_library):
    """Dictionary matching, domain filter and context checks for 200 abstracts. Budget: 20 ms per document."""
    kb, ids = linking_library
    start = time.perf_counter()
    report = kb.link_concepts(ids)
    per_doc = (time.perf_counter() - start) / len(ids)
    assert report.mentions > 1000
    assert per_doc < 0.020, f"linking {per_doc * 1000:.1f} ms per document"


def test_dictionary_build_and_name_resolution_are_fast(linking_library, benchmark):
    from vectorscout.knowledge.dictionary import Dictionary
    from vectorscout.storage.repos import concepts as repo

    kb, _ = linking_library
    start = time.perf_counter()
    Dictionary(repo.all_aliases(kb.db.conn), 0)
    assert time.perf_counter() - start < 0.2, "rebuilding the matcher after new aliases"
    assert mean_seconds(benchmark, lambda: kb.resolve_concept("retreival augmented generaton"), runs=20) < 0.05


# -- Phase 4: scan and source add (network faked; limiter waits on a fake clock) ---------------------------


def big_arxiv_list(n: int = 600) -> str:
    """A busy day's arXiv list, in the rss.arxiv.org format (generated, not a real feed)."""
    items = "".join(
        f"<item><title>Generated paper {i} on sparse attention and agents</title>"
        f"<link>https://arxiv.org/abs/2612.{i:05d}</link>"
        f"<description>arXiv:2612.{i:05d}v1 Announce Type: new \nAbstract: We study topic {i % 37} with "
        f"transformers, retrieval and reinforcement learning across {i} benchmarks.</description>"
        f"<pubDate>Sat, 19 Dec 2026 00:00:00 -0500</pubDate><arxiv:announce_type>new</arxiv:announce_type>"
        f"<dc:creator>Author {i}</dc:creator></item>" for i in range(1, n + 1))
    return ('<?xml version="1.0"?><rss xmlns:arxiv="http://arxiv.org/schemas/atom" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" version="2.0"><channel><title>cs.LG</title>'
            f"{items}</channel></rss>")


def test_cold_scan_overhead_and_only_opening_chunks_are_embedded(scan_shell, clock):
    web = feed_web(clock)
    web.routes[("rss.arxiv.org", "/rss/cs.LG")] = [httpx.Response(200, text=big_arxiv_list())]
    shell, _, _ = scan_shell(web=web)
    start = time.perf_counter()
    step = shell.handle("scan").steps[0]
    elapsed = time.perf_counter() - start
    assert step.status == "ok"
    print(f"\ncold scan with 600 list papers: {elapsed:.2f} s (fake network and embedder)")
    assert elapsed < 10, "budget 30 s includes real network; our own work must be a small part"
    conn = shell.db.conn
    docs = conn.execute("SELECT count(*) FROM documents").fetchone()[0]
    vectors = conn.execute("SELECT count(*) FROM chunk_vectors").fetchone()[0]
    assert docs > 600 and vectors < 40, "list papers are not embedded; recent items only their opening chunk"


def test_warm_scan_under_3s(scan_shell, benchmark):
    shell, _, web = scan_shell()
    shell.handle("scan")
    requests = len(web.requests)
    assert mean_seconds(benchmark, lambda: shell.handle("scan"), runs=10) < 3
    assert len(web.requests) == requests


def test_source_add_under_5s(scan_shell, clock):
    web = FakeWeb(clock)
    web.add("https://example-ai.org/robots.txt", httpx.Response(404))
    web.add("https://example-ai.org/", httpx.Response(200, text='<head><link rel="alternate" '
                                                               'type="application/rss+xml" href="/feed/"></head>'))
    web.add("https://example-ai.org/feed/", httpx.Response(200, text=recording("feed_marktechpost.xml")))
    shell, _, _ = scan_shell(web=web, confirm=[True])
    start = time.perf_counter()
    step = shell.handle("source add example-ai.org").steps[0]
    assert step.status == "ok" and time.perf_counter() - start < 5


# -- Phase 5: the prerequisite graph (bundled evidence, no network) ----------------------------------------


@pytest.fixture(scope="module")
def graph_db(tmp_path_factory):
    from vectorscout.knowledge.api import KnowledgeAPI
    from vectorscout.storage.db import Database

    from conftest import HashingEmbedder

    db = Database(tmp_path_factory.mktemp("graph") / "v.db")
    kb = KnowledgeAPI(db, HashingEmbedder())
    kb.concepts.ensure_seed()
    yield kb
    db.close()


def test_cold_graph_install_is_a_one_time_second_or_two(graph_db):
    """Scoring and storing the whole bundled graph, once per database (and per new bundle)."""
    start = time.perf_counter()
    added = graph_db.graph.ensure()
    elapsed = time.perf_counter() - start
    assert added > 1000
    assert elapsed < 5.0, f"graph install {elapsed:.2f} s"


def test_cached_prerequisites_read_well_under_the_first_frame_budget(graph_db, benchmark):
    """`foundation` (cached) must draw its first frame within 300 ms; the graph read is a small part of it."""
    graph_db.graph.ensure()
    graph = graph_db.graph.prerequisites("Q85810444", depth=2, with_evidence=True)
    assert graph.edges
    assert mean_seconds(benchmark, lambda: graph_db.graph.prerequisites("Q85810444", depth=2, with_evidence=True),
                        runs=20) < 0.05


# -- Phase 6: map commands on a built graph (budget: 300 ms to the first frame) ---------------------


def _no_key(**kwargs):
    from vectorscout.ai.client import AIUnavailable

    raise AIUnavailable("no credentials")


@pytest.mark.parametrize("line", ["foundation transformer", "jargon transformer", 'core "machine learning"'])
def test_cached_map_commands_render_under_300ms(search_shell, benchmark, line):
    shell, _ = search_shell(key=False, ai=_no_key)
    shell.handle(line)  # installs the bundled graph once (measured separately above)
    assert mean_seconds(benchmark, lambda: shell.handle(line), runs=10) < 0.3


@pytest.mark.parametrize("command", ["isolate", "learn", "explain", "deep", "working"])
def test_saved_concept_answers_render_under_200ms(search_shell, web, benchmark, command):
    """Phase 7: a saved answer is shown without a call; evidence is re-read to check it is still current."""
    from conftest import WIKI, FakeClaude, concept_answer, wiki_page

    web.add(WIKI, wiki_page)
    shell, _ = search_shell(ai=FakeClaude([concept_answer]))
    assert shell.handle(f"{command} attention").steps[-1].status == "ok"
    assert mean_seconds(benchmark, lambda: shell.handle(f"{command} attention"), runs=10) < 0.2


def test_teach_first_lesson_and_next_lesson_within_budget(search_shell, web):
    """Phase 8 (PLAN.md §9: < 3 s to the first lesson, < 2 s between lessons), with the model faked: this is
    VectorScout's own time (graph read, evidence, checks, saving), not the provider's."""
    from conftest import WIKI, FakeClaude, map_answer, teach_answer, wiki_page

    web.add(WIKI, wiki_page)
    shell, _ = search_shell(ai=FakeClaude([lambda k: teach_answer(k) or map_answer(k)] * 60))
    shell.handle("path create course")
    shell.handle("foundation transformer")  # the graph is built once (measured with the map commands)
    start = time.perf_counter()
    assert shell.handle("teach transformer").steps[-1].status == "ok"
    first = time.perf_counter() - start
    start = time.perf_counter()
    assert shell.handle("continue").steps[-1].status == "ok"
    following = time.perf_counter() - start
    assert first < 3.0 and following < 2.0, (first, following)


def test_doc_builds_a_typical_teach_document_within_budget(search_shell, web):
    """Phase 9 (PLAN.md §10: `doc` < 10 s for a typical `teach` document): a whole course as study notes, with
    its concept map, contents and bibliography; the first build includes importing matplotlib and Typst."""
    from conftest import WIKI, course_shell, run_ok, wiki_page

    web.add(WIKI, wiki_page)
    shell = course_shell(search_shell, 1)
    out = run_ok(shell, "continue")
    while not out.title.startswith("Recap"):
        out = run_ok(shell, "continue")
    start = time.perf_counter()
    saved = run_ok(shell, 'doc session "Transformer course"')
    took = time.perf_counter() - start
    assert "Transformer course" in saved.blocks[0].text
    assert took < 10.0, took


@pytest.mark.parametrize("line", ['expand "quantization"', 'archive "natural language processing"',
                                  'whatif "retrieval-augmented generation with a knowledge graph"'])
def test_research_commands_cold_and_warm_within_budget(search_shell, web, clock, line):
    """Phase 10 (PLAN.md §10: `expand`, `archive`, `whatif` < 15 s with progress). Cold: the searches (their
    rate-limit waits counted on the test clock) and one call; warm: the same day, nothing asked again."""
    from conftest import WIKI, research_model, run_ok, wiki_page

    web.add(WIKI, wiki_page)
    shell, _ = search_shell(ai=research_model())
    run_ok(shell, "path create study")
    timings = []
    for _ in range(2):
        waited, start = clock(), time.perf_counter()
        run_ok(shell, line)
        timings.append(time.perf_counter() - start + (clock() - waited) / 1000)
    cold, warm = timings
    assert cold < 15.0, cold
    assert warm < 1.0, warm


def test_scan_week_warm_within_the_scan_budget(scan_shell, monkeypatch):
    """`scan week` when no source is due: grouping and a saved answer, like a warm `scan` (< 3 s)."""
    from vectorscout.knowledge import stories

    from conftest import research_model, run_ok

    monkeypatch.setattr(stories, "TREND_SIMILARITY", 0.3)
    shell, _, _ = scan_shell(ai=research_model())
    run_ok(shell, "scan week")
    start = time.perf_counter()
    run_ok(shell, "scan week")
    assert time.perf_counter() - start < 3.0

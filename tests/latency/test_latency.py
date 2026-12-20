"""Latency budgets from PLAN.md §10 for the phases built so far (0–2)."""

import os
import subprocess
import sys
import time

import pytest

from vectorscout.commands.catalog import build_registry
from vectorscout.commands.help import _overview
from vectorscout.rendering.render import Renderer
from vectorscout.syntax import parse_line

from conftest import make_console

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

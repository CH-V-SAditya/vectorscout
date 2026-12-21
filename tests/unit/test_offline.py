"""Phase 11: offline behaviour — every request fails to connect; commands explain, never crash or hang."""

from __future__ import annotations

import httpx
import pytest

from vectorscout.commands.catalog import build_registry
from vectorscout.config import Settings
from vectorscout.shell.app import Shell
from vectorscout.shell.ui import ScriptedUI

from conftest import HashingEmbedder, make_console

LINES = ['search "mixture of experts"', 'learn "attention"', 'foundation "transformer"', "scan",
         'focus "agents"', 'expand "attention"', 'archive "machine learning"', 'whatif "RAG over a graph"',
         "scan week", 'teach "attention"', 'source add https://example.org', 'jargon "RAG"']
LOCAL = ['core "machine learning"', 'ask "what is RAG?"', "help", "session list"]  # need no network


OFFLINE_WORDS = ("could not be reached", "Could not reach", "could not propose", "you may be offline",
                 "did not answer", "Nothing", "No ", "left out")


class Offline:
    def __init__(self):
        self.requests = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        raise httpx.ConnectError("[Errno 11001] getaddrinfo failed", request=request)


class NoModel:
    """What the providers raise when the API cannot be reached (claude.py / gemini.py map the SDK's errors)."""

    def __init__(self):
        self.calls = 0

    def __call__(self, **kwargs):
        from vectorscout.ai.errors import AIError

        self.calls += 1
        raise AIError("Could not reach the Claude API (network problem).")


@pytest.fixture
def offline_shell(settings, clock):
    web, model = Offline(), NoModel()
    console, buffer = make_console(width=140)
    s = Settings(home=settings.home, ai_provider="claude", anthropic_api_key="test-key")
    shell = Shell(s, console, ui=ScriptedUI(), plain=True, registry=build_registry(), embedder=HashingEmbedder(),
                  http_transport=httpx.MockTransport(web.handle), ai_create=model,
                  limiter_options={"clock_ms": clock, "sleep": clock.sleep, "jitter_ms": lambda: 0})
    shell.handle("path create offline")  # so path-bound commands reach the network
    shell.handle("session new offline")
    buffer.truncate(0)
    buffer.seek(0)
    yield shell, buffer, web, clock, model
    shell.close()


@pytest.mark.parametrize("line", LINES)
def test_offline_commands_explain_and_never_crash(offline_shell, line):
    shell, buffer, web, clock, model = offline_shell
    start = clock()
    result = shell.handle(line)
    text = buffer.getvalue()
    assert "failed unexpectedly" not in text and "Traceback" not in text, text[-800:]
    assert result is not None
    assert web.requests or model.calls, "the command must actually try the network or the model"
    assert any(x in text for x in OFFLINE_WORDS), text[-800:]
    assert clock() - start < 60_000, f"waited {(clock() - start) / 1000:.0f} s (fake clock) before giving up"


def test_offline_scan_says_so_once_instead_of_once_per_source(offline_shell):
    shell, buffer, web, _, _ = offline_shell
    shell.handle("scan")
    text = buffer.getvalue()
    assert "sources could be reached; you may be offline" in text
    assert text.count("could not be reached") == 0 and text.count("could be reached") == 1 and web.requests > 0


@pytest.mark.parametrize("line", LOCAL)
def test_commands_that_need_no_network_work_offline(offline_shell, line):
    shell, buffer, web, _, model = offline_shell
    result = shell.handle(line)
    assert result is not None and result.status in ("ok", "partial"), buffer.getvalue()[-800:]
    assert web.requests == 0 and model.calls == 0


def test_sources_answering_with_errors_are_not_called_offline(settings, clock):
    """503s and 404s are the sites' problems, listed per source; "you may be offline" is for no answer at all."""
    console, buffer = make_console(width=140)
    s = Settings(home=settings.home, ai_provider="claude", anthropic_api_key="test-key")
    shell = Shell(s, console, ui=ScriptedUI(), plain=True, registry=build_registry(), embedder=HashingEmbedder(),
                  http_transport=httpx.MockTransport(lambda req: httpx.Response(503)), ai_create=NoModel(),
                  limiter_options={"clock_ms": clock, "sleep": clock.sleep, "jitter_ms": lambda: 0})
    try:
        shell.handle("scan")
        text = buffer.getvalue()
        assert "you may be offline" not in text and text.count("could not be reached") > 1
    finally:
        shell.close()


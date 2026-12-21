from __future__ import annotations

import io
import os
from pathlib import Path

import pytest
from rich.console import Console

from vectorscout.commands.catalog import build_registry
from vectorscout.commands.context import CommandContext
from vectorscout.commands.registry import Registry
from vectorscout.config import Settings
from vectorscout.rendering.model import Item, ItemList, Output, Paragraph, Source
from vectorscout.shell.app import Shell
from vectorscout.shell.ui import ScriptedUI


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(home=tmp_path / "home")


def make_console(width: int = 120, terminal: bool = False) -> tuple[Console, io.StringIO]:
    buffer = io.StringIO()
    console = Console(file=buffer, width=width, force_terminal=terminal, color_system=None,
                      highlight=False, legacy_windows=False)
    return console, buffer


def sample_output(command: str = "foundation", subject: str = "RAG") -> Output:
    """An output shaped like a foundation map: numbered items with children."""
    out = Output(command=command, title=f"Foundations of {subject}", subject=subject)
    out.blocks.append(Paragraph(f"{subject} builds on these ideas [S1]."))
    out.blocks.append(
        ItemList(
            style="tree",
            items=[
                Item("Language models", "predict the next token", children=[
                    Item("Tokens"), Item("Training data"),
                ]),
                Item("Embeddings", "text as vectors", children=[Item("Vector similarity")]),
                Item("Information retrieval", "finding relevant text"),
            ],
        )
    )
    out.sources.append(Source("S1", "Retrieval-Augmented Generation", "https://arxiv.org/abs/2005.11401",
                              publisher="arXiv", date="2020-05-22", kind="paper"))
    out.suggestions = [f'learn "{subject}"', "learn > [2]"]
    return out


class Calls:
    def __init__(self) -> None:
        self.log: list[tuple[str, str | None]] = []


def fake_registry(calls: Calls) -> Registry:
    """The real registry with fake handlers for a few planned commands."""
    registry = build_registry()

    def foundation(ctx: CommandContext) -> Output:
        calls.log.append(("foundation", ctx.subject))
        return sample_output("foundation", ctx.subject or "?")

    def simple(name: str):
        def handler(ctx: CommandContext) -> Output:
            calls.log.append((name, ctx.subject))
            out = Output(command=name, title=f"{name}: {ctx.subject}", subject=ctx.subject)
            out.blocks.append(ItemList(items=[Item(f"{ctx.subject} part A"), Item(f"{ctx.subject} part B")]))
            return out
        return handler

    def failing(ctx: CommandContext) -> Output:
        from vectorscout.commands.context import CommandError

        calls.log.append(("search", ctx.subject))
        raise CommandError("no network")

    def uncited(ctx: CommandContext) -> Output:
        calls.log.append(("ask", ctx.subject))
        out = Output(command="ask", subject=ctx.subject)
        out.blocks.append(Paragraph("An unsupported claim [S9]."))
        return out

    def jargon(ctx: CommandContext) -> Output:
        calls.log.append(("jargon", ctx.subject))
        out = Output(command="jargon", subject=ctx.subject)
        out.blocks.append(ItemList(items=[Item(f"term {i}") for i in range(1, 8)]))
        return out

    registry.set_handler("foundation", foundation)
    registry.set_handler("jargon", jargon)
    for name in ("learn", "explain", "deep", "isolate", "teach", "working"):
        registry.set_handler(name, simple(name))
    registry.set_handler("search", failing)
    registry.set_handler("ask", uncited)
    return registry


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch):
    """Safety net: the normal test run never reaches the network (the live test opts out)."""
    if os.environ.get("VECTORSCOUT_LIVE") == "1":
        return

    def refuse(self, request):
        raise RuntimeError(f"real network access in a test: {request.url}")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)


@pytest.fixture(autouse=True)
def no_real_keyring(monkeypatch):
    """Safety net: tests never read or write the OS keyring; shells get an empty in-memory store."""
    from vectorscout import keys
    from vectorscout.shell import app

    def refuse(self):  # pytest.fail is a BaseException: OSKeyStore's `except Exception` cannot hide it
        pytest.fail("the OS keyring was used in a test")

    monkeypatch.setattr(keys.OSKeyStore, "_keyring", refuse)
    monkeypatch.setattr(app, "OSKeyStore", keys.MemoryKeyStore)


@pytest.fixture
def calls() -> Calls:
    return Calls()


@pytest.fixture
def shell_factory(settings: Settings, calls: Calls):
    shells: list[Shell] = []

    def make(confirm: list[bool] | None = None, run_proposals: bool = False, fake: bool = True,
             choices: list[str] | None = None, planned: bool = False, secrets: list[str] | None = None,
             keys=None):
        console, buffer = make_console()
        ui = ScriptedUI(confirm_answers=confirm, run_proposals=run_proposals, choices=choices, secrets=secrets)
        registry = fake_registry(calls) if fake else build_registry()
        if planned:
            with_planned(registry)
        # No network and no model download: every URL answers 404 unless a test routes it.
        shell = Shell(settings, console, ui=ui, plain=True, registry=registry,
                      http_transport=FakeWeb().transport, embedder=HashingEmbedder(), keys=keys)
        shells.append(shell)
        return shell, buffer, ui
    yield make
    for shell in shells:
        shell.close()


def with_planned(registry):
    """Every MVP command is built; planned-command behaviour is tested with this stand-in (Phase 12)."""
    from vectorscout.commands.registry import ArgKind, CommandSpec, Cost

    registry.add(CommandSpec(name="roadmap", group="Basics", summary="A command planned for later (tests only)",
                             syntax="roadmap status", accepts="an action", cost=Cost.FREE, phase=12,
                             arg=ArgKind.OPTIONAL_TEXT, examples=[("roadmap status", "Not built yet")]))
    return registry


# -- Phase 2 helpers: no network, no model download, no API calls -------------------

import hashlib  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
import re  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from urllib.parse import urlsplit  # noqa: E402

import httpx  # noqa: E402

TESTS = Path(__file__).parent
RECORDINGS = TESTS / "api" / "recordings"
FIXTURES = TESTS / "fixtures"


def recording(name: str) -> str:
    path = RECORDINGS / name if (RECORDINGS / name).exists() else FIXTURES / name
    return path.read_text(encoding="utf-8")


class HashingEmbedder:
    """Deterministic bag-of-words vectors (384 dims): similar words → similar vectors, no model."""

    name = "test-hashing"
    dimensions = 384

    def __init__(self) -> None:
        self.passages = 0
        self.queries = 0

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.dimensions
        for word in re.findall(r"\w+", text.lower()):
            h = int(hashlib.md5(word.encode()).hexdigest(), 16)
            v[h % self.dimensions] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def embed_passages(self, texts):
        self.passages += len(texts)
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        self.queries += 1
        return self._vec(text)


class FakeClock:
    """Milliseconds that advance only when the code sleeps (or the test says so)."""

    def __init__(self, start_ms: int = 1_800_000_000_000) -> None:
        self.ms = start_ms
        self.sleeps: list[float] = []

    def __call__(self) -> int:
        return self.ms

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.ms += int(seconds * 1000)

    def advance(self, seconds: float) -> None:
        self.ms += int(seconds * 1000)


class FakeWeb:
    """An httpx transport serving recorded responses by host and path; records every request."""

    def __init__(self, clock: FakeClock | None = None) -> None:
        self.routes: dict[tuple[str, str], list] = {}
        self.requests: list[httpx.Request] = []
        self.request_times: list[tuple[str, int]] = []
        self.clock = clock

    def add(self, url: str, *responses) -> FakeWeb:
        parts = urlsplit(url)
        self.routes.setdefault((parts.hostname, parts.path), []).extend(responses)
        return self

    def standard(self) -> FakeWeb:
        """arXiv search and Semantic Scholar search answer with the recordings, every time."""
        self.add("https://export.arxiv.org/api/query",
                 lambda req: httpx.Response(200, text=recording("arxiv_search_quantization.xml")))
        self.add("https://api.semanticscholar.org/graph/v1/paper/search",
                 lambda req: httpx.Response(200, text=recording("s2_search_sample.json")))
        return self

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.clock is not None:
            self.request_times.append((request.url.host, self.clock()))
        queue = self.routes.get((request.url.host, request.url.path))
        if not queue:
            return httpx.Response(404, text="no route in FakeWeb")
        item = queue[0] if len(queue) == 1 else queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item(request) if callable(item) else item

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def hosts(self) -> list[str]:
        return [r.url.host for r in self.requests]


def _evidence_ids(kwargs) -> list[str]:
    text = kwargs["messages"][0]["content"]
    return list(dict.fromkeys(re.findall(r"^\[(S\d+)\]", text, flags=re.M)))


class FakeClaude:
    """Stands in for `client.messages.create`; answers are built from the evidence IDs in the prompt."""

    def __init__(self, answers=None) -> None:
        self.calls: list[dict] = []
        self.answers = list(answers or [])  # each: dict | str | callable(kwargs) -> dict | SimpleNamespace

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        spec = self.answers.pop(0) if self.answers else None
        if callable(spec):
            spec = spec(kwargs)
        if isinstance(spec, SimpleNamespace):
            return spec
        if spec is None:
            ids = _evidence_ids(kwargs)[:2] or ["S1"]
            spec = {"summary": f"Quantization stores weights in fewer bits [{ids[0]}]. "
                               f"Errors from rounding can be compensated during training [{ids[-1]}].",
                    "gaps": ""}
        text = spec if isinstance(spec, str) else json.dumps(spec)
        return message(text, model=kwargs["model"])


def message(text: str, *, model: str = "claude-haiku-5-5", stop_reason: str = "end_turn",
            input_tokens: int = 1500, output_tokens: int = 120, cache_read: int = 0):
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)], stop_reason=stop_reason, model=model,
        usage=SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens,
                              cache_read_input_tokens=cache_read, cache_creation_input_tokens=0),
    )


class FakeGemini:
    """Stands in for `client.models.generate_content`; answers are built from the evidence IDs in the prompt."""

    def __init__(self, answers=None) -> None:
        self.calls: list[dict] = []
        self.answers = list(answers or [])  # each: dict | str | callable(kwargs) -> dict | SimpleNamespace

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        spec = self.answers.pop(0) if self.answers else None
        if callable(spec):
            spec = spec(kwargs)
        if isinstance(spec, SimpleNamespace):
            return spec
        if spec is None:
            ids = list(dict.fromkeys(re.findall(r"^\[(S\d+)\]", kwargs["contents"], flags=re.M)))[:2] or ["S1"]
            spec = {"summary": f"Quantization stores weights in fewer bits [{ids[0]}]. "
                               f"Errors from rounding can be compensated during training [{ids[-1]}].",
                    "gaps": ""}
        text = spec if isinstance(spec, str) else json.dumps(spec)
        return gemini_response(text, model=kwargs["model"])


def graph_answer(known: bool = True, first: str = "neither"):
    """Answers any graph-workflow call by its template: `links` and `links_sourced` with empty lists (`known` as
    given), `prereq` with the same verdict for every pair."""

    def answer(kwargs) -> dict:
        system, contents = request_text(kwargs)
        items = [int(i) for i in re.findall(r"^(\d+)\. ", contents, flags=re.M)]
        if "`prereq` writer" in system:
            return {"verdicts": [{"item": i, "first": first} for i in items]}
        if "`links_sourced` writer" in system:
            return {"foundations": [], "related": []}
        if "`links` writer" in system:
            return {"concepts": [{"item": i, "known": known, "foundations": [], "related": []} for i in items]}
        raise AssertionError(f"unexpected call: {system[:60]}")

    return answer


def request_text(kwargs) -> tuple[str, str]:
    """(system text, user text) of a Gemini or Claude request."""
    if "config" in kwargs:
        return kwargs["config"]["system_instruction"], kwargs["contents"]
    return kwargs["system"][0]["text"], kwargs["messages"][0]["content"]


def calls_for(fake, command: str) -> list[dict]:
    """The fake provider's calls made with one template (Gemini or Claude request shape)."""
    return [c for c in fake.calls if f"`{command}` writer" in request_text(c)[0]]


def gemini_response(text: str | None, *, model: str = "gemini-2.5-flash-lite", finish: str = "STOP",
                    prompt_tokens: int = 1500, output_tokens: int = 120, thoughts: int = 0, cached: int = 0,
                    blocked: str | None = None, thought_text: str | None = None):
    """The shape of a google-genai GenerateContentResponse, as far as the backend reads it."""
    parts = [SimpleNamespace(text=thought_text, thought=True)] if thought_text else []
    if text is not None:
        parts.append(SimpleNamespace(text=text, thought=None))
    candidates = [] if blocked else [SimpleNamespace(content=SimpleNamespace(parts=parts),
                                                     finish_reason=SimpleNamespace(value=finish))]
    return SimpleNamespace(
        candidates=candidates, model_version=model,
        prompt_feedback=SimpleNamespace(block_reason=blocked) if blocked else None,
        usage_metadata=SimpleNamespace(prompt_token_count=prompt_tokens, candidates_token_count=output_tokens,
                                       thoughts_token_count=thoughts, cached_content_token_count=cached),
    )


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def web(clock: FakeClock) -> FakeWeb:
    return FakeWeb(clock).standard()


@pytest.fixture
def claude() -> FakeClaude:
    return FakeClaude()


@pytest.fixture
def search_shell(settings: Settings, web: FakeWeb, claude: FakeClaude, clock: FakeClock):
    """A real shell and registry with the network, the model and the embedder faked."""
    shells: list[Shell] = []

    def make(*, key: bool = True, ai=None, embedder=None):
        console, buffer = make_console(width=140)
        s = Settings(home=settings.home, ai_provider="claude", anthropic_api_key="test-key" if key else None)
        shell = Shell(s, console, ui=ScriptedUI(), plain=True, registry=build_registry(),
                      embedder=embedder or HashingEmbedder(), http_transport=web.transport,
                      ai_create=ai if ai is not None else claude,
                      limiter_options={"clock_ms": clock, "sleep": clock.sleep, "jitter_ms": lambda: 0})
        shells.append(shell)
        return shell, buffer

    yield make
    for shell in shells:
        shell.close()


# -- Phase 4 helpers: followed sources answer with their recordings -------------------------

from datetime import UTC, datetime  # noqa: E402

from vectorscout.commands.catalog import build_registry as _build_registry  # noqa: E402

NOW = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
BLOGS = {
    "https://www.marktechpost.com/feed/": "marktechpost",
    "https://www.kdnuggets.com/feed": "kdnuggets",
    "https://huggingface.co/blog/feed.xml": "hf_blog",
    "https://openai.com/news/rss.xml": "openai",
    "https://magazine.sebastianraschka.com/feed": "ahead_of_ai",
}
ROBOTS = {"www.kdnuggets.com": "kdnuggets", "huggingface.co": "hf_blog", "openai.com": "openai",
          "magazine.sebastianraschka.com": "ahead_of_ai"}


def feed_web(clock) -> FakeWeb:
    """Every default source answers with its recording; MarkTechPost refuses robots.txt (403), as it did."""
    web = FakeWeb(clock)
    headers = json.loads(recording("feed_headers.json"))
    for url, name in BLOGS.items():
        h = {k: v for k, v in headers[name].items() if k != "content-type"}
        web.add(url, lambda req, n=name, h=h: httpx.Response(200, text=recording(f"feed_{n}.xml"), headers=h))
    for host, name in ROBOTS.items():
        web.add(f"https://{host}/robots.txt", httpx.Response(200, text=recording(f"robots_{name}.txt")))
    web.add("https://www.marktechpost.com/robots.txt", httpx.Response(403, text="Forbidden"))
    def answer(name):
        return lambda req: httpx.Response(200, text=recording(name))

    web.add("https://rss.arxiv.org/rss/cs.AI", answer("arxiv_rss_sample.xml"))
    for cat in ("cs.LG", "cs.CL"):
        web.add(f"https://rss.arxiv.org/rss/{cat}", answer("arxiv_rss_cs_AI.xml"))
    web.add("https://huggingface.co/api/daily_papers", answer("hf_daily_papers.json"))
    return web


def cards(kwargs) -> dict:
    """A valid card for every story in the prompt; relevance cycles High, Medium, Low."""
    ids = _evidence_ids(kwargs)
    levels = ["High", "Medium", "Low"]
    return {"cards": [{"story": sid, "headline": f"Headline for {sid}", "why_it_matters": f"Why {sid} matters.",
                       "details": [f"{sid} detail one", f"{sid} detail two"], "category": "Models",
                       "relevance": levels[i % 3]} for i, sid in enumerate(ids)]}


@pytest.fixture
def scan_shell(settings, clock):
    shells = []

    def make(*, web: FakeWeb | None = None, ai=None, confirm=None, key: bool = True):
        console, buffer = make_console(width=140)
        s = Settings(home=settings.home, ai_provider="claude", anthropic_api_key="test-key" if key else None)
        web = web or feed_web(clock)
        shell = Shell(s, console, ui=ScriptedUI(confirm_answers=confirm), plain=True, registry=_build_registry(),
                      embedder=HashingEmbedder(), http_transport=web.transport,
                      ai_create=ai if ai is not None else FakeClaude([cards] * 10),
                      limiter_options={"clock_ms": clock, "sleep": clock.sleep, "jitter_ms": lambda: 0})
        shell.start()
        shell.services.scan.now = lambda: NOW
        shells.append(shell)
        return shell, buffer, web

    yield make
    for shell in shells:
        shell.close()


# -- Phase 7 helpers: a Wikipedia introduction for any title, and valid answers for each concept command --

from urllib.parse import parse_qs  # noqa: E402

WIKI = "https://en.wikipedia.org/w/api.php"


def wiki_page(req: httpx.Request) -> httpx.Response:
    title = parse_qs(req.url.query.decode())["titles"][0]
    extract = f"{title} is a technique in machine learning. It is widely used in modern models."
    return httpx.Response(200, json={"query": {"pages": {"1": {"title": title, "extract": extract}}}})


def _evidence_in(kwargs) -> list[str]:
    _, contents = request_text(kwargs)
    return list(dict.fromkeys(re.findall(r"^\[(S\d+)\]", contents, flags=re.M))) or ["S1"]


def cite(s: str, kwargs) -> str:
    """A sentence citing the first evidence ID in the request."""
    return f"{s} [{_evidence_in(kwargs)[0]}]."


CONCEPT_ANSWERS = {
    "isolate": lambda k: {"idea": cite("It weighs inputs by relevance", k), "examples": ["Reading a sentence."]},
    "explain": lambda k: {"explanation": cite("It picks what matters", k), "analogy": "Like a highlighter."},
    "learn": lambda k: {"what_it_is": cite("A way to weigh inputs", k),
                        "how_it_works": cite("Scores, then weights", k), "example": "Translating a sentence.",
                        "where_used": cite("In transformers", k)},
    "deep": lambda k: {"levels": [
        {"stage": stage, "ideas": [{"name": f"{stage} idea", "text": cite("A point", k)}]}
        for stage in ("simple", "intermediate", "advanced")]},
    "working": lambda k: {"steps": [cite(f"Step {n}", k) for n in range(1, 7)]},
    "compare": lambda k: {"rows": [{"aspect": a, "a": cite("A side", k), "b": "B side."}
                                   for a in ("Goal", "Cost", "Data")],
                          "summary": cite("Use A for one thing", k)},
    "ask": lambda k: {"answer": cite("Fewer bits per weight", k), "details": [cite("Rounding errors", k)],
                      "covered": True},
}


def concept_answer(kwargs) -> dict | None:
    """A valid answer for the concept-command template in the request (None for other templates)."""
    system, _ = request_text(kwargs)
    for name, build in CONCEPT_ANSWERS.items():
        if f"`{name}` writer" in system:
            return build(kwargs)
    return None


def teach_answer(kwargs) -> dict | None:
    """A valid `teach` lesson for the lesson kind in the request (None for other templates). The main lesson's
    parts build on the foundations listed in the task, by their exact names."""
    system, contents = request_text(kwargs)
    if "`teach` writer" not in system:
        return None
    if "lesson 1, what it is" in contents:
        return {"definition": cite("It is a model design", kwargs),
                "picture": cite("Tokens look at each other", kwargs)}
    if "the final lesson" in contents:
        listed = contents.split("builds_on):", 1)[1].split("\n\n", 1)[0]
        names = [m for m in re.findall(r"^- (.+?): ", listed, flags=re.M)]
        return {"overview": cite("The parts fit together", kwargs),
                "parts": [{"name": f"Part {i}", "text": cite("A part", kwargs), "builds_on": names[i:i + 1]}
                          for i in range(3)]}
    return {"lesson": cite("This foundation works like so", kwargs), "connection": "This is the part that helps.",
            "example": "A small example."}


# -- Phase 6 helper (shared since Phase 8): the graph workflow's answers for `transformer` --

FOUNDATIONS = {
    "transformer": [("attention", "weights tokens by relevance"),
                    ("artificial neural network", "the model family it belongs to"),
                    ("softmax function", "turns scores into attention weights")],
}
RELATED = {"transformer": [("long short-term memory", "alternative to", "the sequence model it replaced")]}


def map_answer(kwargs) -> dict:
    """Answers the graph workflow's calls: `links` from FOUNDATIONS and RELATED, nothing else proposed."""
    system, contents = request_text(kwargs)
    if "`links` writer" in system:
        items = re.findall(r"^(\d+)\. (.+?) — ", contents, flags=re.M)
        return {"concepts": [
            {"item": int(n), "known": True,
             "foundations": [{"name": name, "why": why} for name, why in FOUNDATIONS.get(label, [])],
             "related": [{"name": name, "relation": rel, "why": why} for name, rel, why in RELATED.get(label, [])]}
            for n, label in items]}
    items = [int(i) for i in re.findall(r"^(\d+)\. ", contents, flags=re.M)]
    if "`prereq` writer" in system:
        return {"verdicts": [{"item": i, "first": "neither"} for i in items]}
    return {"foundations": [], "related": []}


# -- Phase 9 helpers: a course to put in documents --------------------------------------------

def teach_model(**overrides) -> FakeClaude:
    """A model that writes lessons (and maps), with replies overridden by a marker in the request."""

    def pick(kwargs):
        system, contents = request_text(kwargs)
        for marker, reply in overrides.items():
            if marker in contents:
                return reply(kwargs) if callable(reply) else reply
        return teach_answer(kwargs) or map_answer(kwargs)

    return FakeClaude([pick] * 80)


def run_ok(shell, line: str) -> Output:
    step = shell.handle(line).steps[-1]
    assert step.status == "ok", step.message
    return step.output


def course_shell(search_shell, lessons: int = 2, path: str | None = "study"):
    """A shell in path `path` with the first `lessons` lessons of `teach transformer` taken."""
    shell, _ = search_shell(ai=teach_model())
    if path:
        run_ok(shell, f"path create {path}")
    if lessons:
        run_ok(shell, "teach transformer")
    for _ in range(lessons - 1):
        run_ok(shell, "continue")
    return shell


# -- database reads only tests need (the app never reads these rows back this way) --------------

def host_row(conn, host: str):
    return conn.execute("SELECT * FROM host_limits WHERE host = ?", (host,)).fetchone()


def fetch_log(conn, host: str | None = None) -> list:
    if host is None:
        return list(conn.execute("SELECT * FROM fetch_log ORDER BY id"))
    return list(conn.execute("SELECT * FROM fetch_log WHERE host = ? ORDER BY id", (host,)))


def all_sources(conn) -> list:
    return list(conn.execute("SELECT * FROM sources ORDER BY id"))


# -- Phase 10 helpers: valid answers for the research commands -------------------------------------

def evidence_years(kwargs) -> dict[str, int]:
    """Evidence ID → year, from the "[S1] Title — Publisher — 1997-11-15" lines of the request."""
    _, contents = request_text(kwargs)
    return {sid: int(y) for sid, y in re.findall(r"^\[(S\d+)\] .* — (\d{4})[-\d]*$", contents, flags=re.M)}


def research_answer(kwargs) -> dict | None:
    """A valid answer for a research template in the request (None for other templates)."""
    system, contents = request_text(kwargs)
    ids = _evidence_in(kwargs)

    def c(n: int) -> str:
        return f"[{ids[n % len(ids)]}]"

    if "`expand` writer" in system:
        return {"overview": f"It is a method {c(0)}. It matters for efficient models {c(1)}.",
                "sections": [{"heading": h, "text": f"{h} is described here {c(n)}. Sources agree {c(n + 1)}."}
                             for n, h in enumerate(["How it works", "Variants", "Limits"])],
                "open_questions": ""}
    if "`archive` writer" in system:
        dated = sorted(evidence_years(kwargs).items(), key=lambda kv: (kv[1], int(kv[0][1:])))[:8]
        titles = dict(re.findall(r"^\[(S\d+)\] (.*?) — ", contents, flags=re.M))
        milestones = [{"concept": titles[sid].removesuffix(" (Wikidata)"), "period": str(year),
                       "why_it_mattered": f"It changed the field [{sid}].",
                       "what_came_next": f"Later work built on it [{dated[min(i + 1, len(dated) - 1)][0]}]."}
                      for i, (sid, year) in enumerate(dated)]
        return {"milestones": milestones[::-1], "summary": f"The field moved step by step [{dated[0][0]}]."}
    if "`whatif` writer" in system:
        return {"idea": "The idea, restated.",
                "related": [{"source": s, "relation": f"It overlaps the idea [{s}]."} for s in ids[:2]],
                "status": "new combination", "why": f"Its parts exist separately {c(0)}. No source joins them {c(1)}.",
                "whats_new": "Joining the parts.",
                "conclusion": "Against these sources, it looks like a new combination."}
    if "`scan_week` writer" in system:
        clusters = [(int(n), [s.strip() for s in members.split(",")])
                    for n, members in re.findall(r"^Cluster (\d+): (.+)$", contents, flags=re.M)]
        return {"trends": [{"cluster": n, "name": f"Trend {n}", "change": f"Things shift here [{own[0]}].",
                            "signals": [f"A release [{own[-1]}]."]} for n, own in clusters],
                "overview": f"A busy week [{clusters[0][1][0]}]."}
    if "`plan` writer" in system:
        words = [w for w in re.search(r"Idea: (.+)$", contents, flags=re.M).group(1).split()
                 if w.lower() not in {"a", "an", "the", "that", "with", "to", "of", "what", "it", "uses"}]
        if "too few papers" in contents:
            return {"queries": [" ".join(words[:2]), " ".join(words[-2:]) + " survey"]}
        return {"queries": [" ".join(words[:3]), " ".join(words[-2:]) + " methods"]}
    if "`search` writer" in system:
        return {"summary": f"It is studied widely {c(0)}. Results vary by method {c(1)}.", "gaps": ""}
    if "`link` writer" in system:
        items = [int(i) for i in re.findall(r"^(\d+)\. ", contents, flags=re.M)]
        return {"choices": [{"item": i, "concept": "none"} for i in items]}
    return None


def research_model(**overrides) -> FakeClaude:
    """A model for the research commands; a reply is overridden while a marker is in the request (a callable
    override may return None to fall through)."""

    def pick(kwargs):
        system, contents = request_text(kwargs)
        for marker, reply in overrides.items():
            if marker in system + contents:
                got = reply(kwargs) if callable(reply) else reply
                if got is not None:
                    return got
        return research_answer(kwargs) or teach_answer(kwargs) or concept_answer(kwargs) or map_answer(kwargs)

    return FakeClaude([pick] * 80)

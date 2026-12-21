# VectorScout — Repository Structure

This is the reference layout for the whole MVP. Every phase adds code in the
places named here. When a new file is needed that this document does not
cover, update this document in the same change.

Related documents:

- `PLAN.md`: what is built, in which phase, and why.
- `docs/API_FLOW.md`: how a typed line flows through the layers, every
  command's flow, and every external API call.
- `docs/DATABASE.md`: the SQLite schema, migrations and query patterns.
- `PROGRESS.md`: what is done, in progress and next.

## 1. Top level

```text
vectorscout/
├── PLAN.md                     # MVP plan: decisions, commands, phases
├── FUTURE_SCOPE.md             # after the MVP
├── PROGRESS.md                 # development log and phase checklist
├── README.md                   # install and quick start
├── VectorScout_Development_Challenges.md
├── docs/
│   ├── REPO_STRUCTURE.md       # this file
│   ├── API_FLOW.md             # request flow, command flows, external APIs
│   └── DATABASE.md             # schema and data access rules
├── pyproject.toml              # dependencies, entry point, pytest and ruff config
├── uv.lock                     # pinned dependency versions (committed)
├── .env.example                # settings template; the real .env is never committed
├── .gitignore
├── scripts/                    # maintainer tools, not shipped in the package
│   ├── build_concepts.py       # rebuilds the bundled concept seed from Wikidata/Wikipedia (P3)
│   ├── build_graph.py          # rebuilds the bundled graph evidence (statements, links, leads) (P5)
│   └── concept_terms.txt       # curated seed terms, with QID pins for verified renames
├── src/vectorscout/            # the application package
└── tests/                      # unit, api, latency, citation and eval tests
```

## 2. Application package: `src/vectorscout/`

```text
src/vectorscout/
├── __init__.py                 # version, tagline
├── __main__.py                 # `python -m vectorscout`
├── cli.py                      # entry point: argument parsing, starts the shell; --usage report (P0, P11)
├── config.py                   # Settings from env/.env: home dir, API key, model IDs (P0)
├── keys.py                     # API keys in the OS keyring; refusing lines that look like keys (P11)
├── report.py                   # --usage: calls, tokens and estimated cost per command from usage_log (P11)
├── syntax.py                   # tokenizer and line parser: steps, groups, references (P0)
├── telemetry.py                # usage log: tokens and latency per step (P0)
│
├── shell/                      # interactive terminal (P0)
│   ├── app.py                  # Shell: banner, prompt loop, one-shot mode
│   ├── banner.py               # VectorScout banner and tagline
│   ├── completion.py           # tab completion and inline syntax hints
│   ├── panel.py                # (planned, P12) the F1 / Ctrl+/ command panel: commands and combinators
│   ├── usage_bar.py            # bottom-right usage: model tokens today, Tavily searches this month (P5b)
│   └── ui.py                   # confirmations and editable proposals (interactive and scripted)
│
├── commands/                   # command definitions and execution
│   ├── registry.py             # CommandSpec, ArgKind, Cost, argument binding (P0)
│   ├── catalog.py              # every command's metadata: syntax, help, examples, phase (P0)
│   ├── examples.py             # example combinations shown by `help examples` (P0)
│   ├── executor.py             # runs a parsed line: failsafe, chains, references, cost guard (P0)
│   ├── context.py              # CommandContext passed to handlers, ShellState (P0)
│   ├── help.py                 # help, help <command>, help combinators, help examples (P0)
│   ├── builtin.py              # exit (P0)
│   ├── workspace.py            # path, switch, session, note, pin, recall (P1)
│   ├── search.py               # search (P2)
│   ├── scan.py                 # scan, focus, source add/list/remove (P4; scan week P10)
│   ├── maps.py                 # foundation [--all], core, jargon (P6)
│   ├── concept.py              # isolate, learn, explain, deep, working, compare, ask (P7)
│   ├── teach.py                # teach and its continue/skip/stop controls (P8)
│   ├── doc.py                  # doc (P9)
│   ├── research.py             # expand, archive, whatif; scan week runs from scan.py (P10)
│   └── keys.py                 # key set / remove / status (P11)
│
├── rendering/                  # how outputs look (P0, extended per phase)
│   ├── model.py                # Output, blocks, Item numbering, references, combine()
│   ├── render.py               # rich and plain renderers, streaming, Sources footer
│   ├── citations.py            # citation contract checks; grouped markers ([S1, S5]) split first
│   └── animation.py            # foundation map animation (P6)
│
├── guidance/                   # help the user find commands (P0, P7)
│   ├── patterns.py             # free plain-English → command patterns (P0)
│   ├── suggestions.py          # next-step suggestions and their validation (P0)
│   └── translate.py            # AI translation when no pattern matches: cached, validated, proposed (P7)
│
├── ai/                         # everything that talks to the language model
│   ├── templates.py            # style templates per command: tone, length, tier (P0)
│   ├── schemas.py              # answer-schema base and parse-with-retry (P0)
│   ├── answers.py              # answer schemas (P2: SearchSummary; P3: SenseChoices; P4: StoryCards;
│   │                           #   P7: one per concept command, Translation)
│   ├── client.py               # provider-neutral contract: schema, check, one retry, usage, warm-up (P2)
│   ├── errors.py               # AIUnavailable, AIError (P2)
│   ├── providers/              # the only code that calls a model API (P2)
│   │   ├── __init__.py         # Reply, Backend protocol, make_backend(settings)
│   │   ├── gemini.py           # default: google-genai, JSON schema output, small thinking
│   │   └── claude.py           # option: anthropic SDK, structured outputs, caching, fallbacks
│   ├── prompts.py              # system text, numbered evidence [S1]…, retry feedback (P2)
│   └── budget.py               # token estimates for the cost guard (planned; not built in P7)
│
├── storage/                    # the only package that runs SQL (P1)
│   ├── db.py                   # connection, pragmas, transactions, sqlite-vec loading
│   ├── migrate.py              # applies numbered migrations
│   ├── migrations/             # 0001_core.sql, 0002_documents.sql, ... (see DATABASE.md)
│   └── repos/                  # one module per table group
│       ├── app_state.py        # active path and session (P1)
│       ├── paths.py
│       ├── sessions.py
│       ├── fetch_state.py      # sources, host_limits, fetch_log (P2); follow/remove, robots_rules (P4)
│       ├── documents.py        # documents, chunks, vectors, path links, search memo, retrieval SQL (P2);
│       │                       #   document_sources, vectors on first use, pruning (P4)
│       ├── concepts.py         # concepts, aliases, mentions, decisions, lookups, linking state (P3)
│       ├── stories.py          # stories, story_documents, ranking signals, recent feed documents (P4)
│       ├── graph.py            # concept_edges, edge_evidence, graph_builds, importance (P5)
│       ├── cache.py            # output_cache, nl_translations, concept_intros, path progress (P7)
│       ├── teach.py            # teach_runs: plan, position, skips, status (P8)
│       └── usage.py
│
├── fetch/                      # the only package that calls external HTTP APIs (P2, P4)
│   ├── pipeline.py             # FetchPipeline: search_papers, poll_due (P2); lookups (P3); discover, follow (P4)
│   ├── scheduler.py            # next poll / retry times (P2)
│   ├── limiter.py              # per-host rate limits persisted in SQLite (P2)
│   ├── http.py                 # httpx client: conditional requests, 429/503 backoff, user agent, fetch log (P2)
│   ├── robots.py               # robots.txt rules (RFC 9309) and Crawl-delay (P4)
│   ├── discovery.py            # <link rel="alternate">, common feed paths, presets (`source add`, P4)
│   ├── normalize.py            # canonical URLs, arXiv IDs, dates, HTML to text, content hashes (P2)
│   └── adapters/               # one parser per source type → SourceDocument
│       ├── base.py
│       ├── arxiv.py            # arXiv API and RSS (P2)
│       ├── semantic_scholar.py # (P2)
│       ├── hf_papers.py        # Hugging Face Daily Papers (P2)
│       ├── feeds.py            # RSS and Atom via feedparser, malformed feeds included (P4)
│       ├── wordpress.py        # WordPress REST API (P4)
│       ├── wikidata.py         # wbsearchentities / wbgetentities requests and parsing (P3)
│       ├── wikipedia.py        # redirect titles as aliases (P3)
│       └── tavily.py           # Tavily web search: request, parsing, error messages (P5b)
│
├── knowledge/                  # the Knowledge API: the single entry point for workflows (P2+)
│   ├── api.py                  # KnowledgeAPI facade used by every workflow
│   ├── embeddings.py           # fastembed wrapper (P2)
│   ├── chunking.py             # splitting documents into chunks (P2)
│   ├── retrieval.py            # hybrid keyword + vector search (P2)
│   ├── dictionary.py           # normalizing, generic words, Aho-Corasick Dictionary, seed loader (P3)
│   ├── linking.py              # link_chunks: weak hits, context similarity, close calls, acronyms (P3)
│   ├── concepts.py             # ConceptIndex: seed install, resolve (exact/fuzzy), add, merge (P3)
│   ├── data/concepts.json.gz   # bundled seed: ~555 concepts, ~4k aliases (Wikidata CC0) (P3)
│   ├── stories.py              # grouping into stories, follow-ups, ranking without AI (P4)
│   ├── data/graph.json.gz      # bundled graph evidence: Wikidata statements, Wikipedia links (P5)
│   └── graph/                  # prerequisite graph (P5)
│       ├── candidates.py       # evidence per concept (bundle or live), link mapping, candidate pairs
│       ├── scoring.py          # RefD, signals, confidence; accepted / pending; all links for a set
│       ├── order.py            # cycles, redundant links, depths, learning order (plain Python)
│       ├── importance.py       # concept importance per domain (for `core`)
│       └── store.py            # ConceptGraph (KnowledgeAPI.graph): install, live build, reads, checks,
│                               #   AI proposals combined with structure (P5b)
│
├── workflows/                  # multi-step command logic (no SQL, no HTTP here)
│   ├── workspace.py            # paths, sessions, notes, pins, recall; the Recorder (P1)
│   ├── search.py               # collect → store → link → retrieve → one cited summary (P2, P3)
│   ├── concepts.py             # ConceptWorkflow: link, AI close calls, topic lookup (P3)
│   ├── scan.py                 # scan, focus: poll → stories → rank → one card call → 3–5 cards (P4; week P10)
│   ├── sources.py              # source add (discover, confirm, follow), list, remove (P4)
│   ├── graph.py                # prerequisites: install, online build, AI proposals and research (P5b),
│   │                           #   batched AI checks (P5)
│   ├── concept_research.py     # research graph (LangGraph, our own nodes): Tavily search → cited
│   │                           #   proposals → one refined search if weak (P5b)
│   ├── maps.py                 # foundation tree, core, jargon from the stored graph; no AI calls of its
│   │                           #   own (P6)
│   ├── concept_commands.py     # shared engine for concept commands: evidence, cache, checks, layouts (P7)
│   ├── teach.py                # course plan from the confirmed graph, one cached lesson per step, recap (P8)
│   ├── research.py             # expand, archive, whatif, scan week: fetch, evidence, one checked call (P10)
│   └── doc.py                  # scope → study notes / journal / outputs → diagrams, images → PDF (P9)
│
└── documents/                  # PDF building (P9); no SQL, no HTTP
    ├── model.py                # Document, sections and parts; to_data: JSON for the template, one bibliography
    ├── build.py                # Typst compile in a temporary folder; safe file names; page count
    ├── diagrams.py             # concept maps and timelines (matplotlib, imported on first use)
    ├── images.py               # checks fetched image bytes, re-encodes as PNG, keeps a local copy
    └── templates/doc.typ       # the Typst template, with a layout per output type
```

## 3. Layering rules

```text
cli / shell
    ↓
commands      (parse arguments, call one workflow, return an Output)
    ↓
workflows     (the steps of a command; decide what to fetch, retrieve and ask)
    ↓
knowledge  ·  ai  ·  fetch
    ↓
storage       (SQLite)
```

1. **Only `storage/` runs SQL.** Everything else calls repository functions.
2. **Only `fetch/` makes HTTP requests to sources.** The one exception is
   `ai/providers/`, which calls the configured model API (Gemini or Claude).
3. **Commands never call `storage/`, `fetch/` or `ai/` directly.** They call a
   workflow, or the Knowledge API for simple reads (for example `path list`).
4. **Workflows** combine the Knowledge API, the fetch pipeline and the AI
   client. They hold no SQL and make no raw HTTP calls.
5. **Rendering knows nothing about where data came from.** It only sees
   `Output` objects.
6. **Every command's result is an `Output`.** Nothing prints directly except
   the shell and the renderer.
7. **No module imports from a layer above it.** (`storage` never imports
   `commands`.)

## 4. Tests: `tests/`

```text
tests/
├── conftest.py                 # shared fixtures: temp home, console, registry; FakeWeb (httpx
│                               #   MockTransport), FakeClaude, FakeGemini, FakeClock, HashingEmbedder
├── unit/                       # pure logic and end-to-end commands, no network
├── api/                        # external services with recorded responses
│   ├── recordings/             # real responses saved from each provider
│   └── test_live.py            # live smoke test, only with VECTORSCOUT_LIVE=1
├── latency/                    # budgets from PLAN.md section 10
├── citation/                   # the citation contract (PLAN.md section 7)
├── e2e/                        # one scripted research session through the real shell (P11)
├── eval/                       # quality evaluations with gold sets (P3, P5, P8)
│   └── gold/                   # hand-labelled data
└── fixtures/                   # hand-written samples in a provider's documented format, where a
                                #   real response could not be recorded (each says so)
```

- Phase 0 and 1 tests moved into these folders at the start of Phase 2.
- The normal test run sends **no** network requests. Live smoke tests are
  marked and run only on demand. Since Phase 4 an autouse fixture in
  `conftest.py` makes any real httpx request fail unless `VECTORSCOUT_LIVE=1`.
- Phase 11 adds `unit/test_keys.py` (keys stored, used at once, never shown, recorded or kept in the history;
  a pasted key refused; the environment winning; a broken keyring), `unit/test_report.py` (the usage report),
  `unit/test_offline.py` (every command with all requests failing: explained, no crash, no long wait) and
  `e2e/test_research_session.py`. An autouse fixture keeps tests away from the real OS keyring.
- Phase 10 adds `unit/test_research.py` (the four commands through the real shell, trend clustering),
  `api/test_research_api.py` (Semantic Scholar filters, failures, empty and contradictory results, one Tavily
  search, `whatif` search planning and its one broader round), `citation/test_research_citations.py`, latency tests for each command cold and warm, and
  `fixtures/s2_classics_sample.json` (older papers in the API's documented shape).
- Phase 6 adds `unit/test_maps.py` (the three commands through the real shell on the bundled graph,
  drill-down, `--all`, progress lines, the reveal, a narrow terminal), map latency tests in
  `latency/test_latency.py` and a citation test per command in `citation/test_graph_citations.py`.
- Phase 5b adds proposal tests to `unit/test_graph.py`, `api/test_graph_api.py` (Claude request
  shape) and `citation/test_graph_citations.py`, and a live stage to `eval/test_prerequisite_eval.py`
  (`VECTORSCOUT_EVAL_PROPOSALS=<file>` saves the answers so re-scoring costs nothing), and a second gold
  set `eval/gold/related.json` (39 concepts) for related concepts. Then `api/test_tavily.py` (adapter,
  POST, errors, every route of the research graph, tracing off), `unit/test_usage_bar.py`, a live
  research test in `api/test_live.py`, and the live A–D comparison in `eval/test_prerequisite_eval.py`.
  Then `eval/test_stage_b_eval.py` (the verifier experiment) and `eval/runs/2026-12-20/` (every saved
  answer behind the Phase 5b figures; re-scored with no API calls). `docs/CASE_STUDY_PREREQUISITES.md`
  tells the whole story for readers outside the project.
- Phase 5 adds `unit/test_graph.py`, `api/test_graph_api.py`,
  `citation/test_graph_citations.py` and `eval/test_prerequisite_eval.py` with its gold set
  `eval/gold/prerequisites.json` (54 concepts). `uv run python tests/eval/test_prerequisite_eval.py`
  prints precision and recall per evidence source.
- Phase 4 adds `unit/test_feeds.py`, `unit/test_scan.py`,
  `api/test_story_cards.py` and `citation/test_scan_citations.py`. Feed and
  robots.txt recordings (`recordings/feed_*.xml`, `recordings/robots_*.txt`)
  are trimmed to three short items so the public repository does not
  redistribute articles.

## 5. Runtime data (not in the repository)

Stored in the VectorScout home directory (default `~/.vectorscout`, or
`VECTORSCOUT_HOME`):

```text
~/.vectorscout/
├── vectorscout.db              # the single SQLite database
├── history.txt                 # prompt history
├── .env                        # optional settings (same keys as .env.example)
├── models/                     # embedding model files, downloaded on first search (~67 MB, P2)
└── documents/                  # PDFs created by `doc` (P9)
```

## 6. Naming conventions

- Modules and functions: `snake_case`; classes: `PascalCase`.
- One command per handler function, named `cmd_<name>` (for example
  `cmd_learn`), registered in `commands/catalog.py`.
- Migrations: `NNNN_short_name.sql`, never edited after they ship.
- Tests: `test_<module or behaviour>.py`; test names describe the behaviour
  (`test_and_stops_after_failure`).

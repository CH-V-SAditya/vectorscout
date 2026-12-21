# VectorScout — Progress

Tracks the build against `PLAN.md` §9. Updated at the end of every working
session and whenever a phase changes state.

Reference documents (read before working on a phase):

- `PLAN.md`: scope, decisions, phase definitions and tests
- `docs/REPO_STRUCTURE.md`: where code goes; layering rules
- `docs/API_FLOW.md`: line lifecycle, interfaces, command flows, external APIs
- `docs/DATABASE.md`: schema, migrations, query patterns

## Phase status

| Phase | Scope | Status |
| --- | --- | --- |
| 0 | Shell, syntax, help, rendering framework, guidance (free parts), usage log | **Done** (2026-12-20) |
| 1 | Storage, paths, sessions | **Done** (2026-12-20) |
| 2 | Fetch pipeline, `search` | **Done** (2026-12-20) |
| 3 | Concept linking | **Done** (2026-12-20) |
| 4 | Feeds, `source`, `scan`, `focus` | **Done** (2026-12-20) |
| 5 | Foundation graph | **Done** (2026-12-20) |
| 5b | AI-proposed concept links (hybrid; added 2026-12-20) | **Done** (2026-12-20): proposals, relatedness, Tavily research graph (LangGraph), usage display; Wikipedia kept by evaluation |
| 6 | `foundation`, `core`, `jargon` | **Done** (2026-12-20) |
| 7 | Concept commands, AI translation of plain English | **Done** (2026-12-20) |
| 8 | `teach` | **Done** (2026-12-20) |
| 9 | `doc` | **Done** (2026-12-20) |
| 10 | `expand`, `archive`, `whatif`, `scan week` | **Done** (2026-12-21) |
| 11 | Evaluation and hardening | Part 1 done and released as 1.0.0rc1 (branch `release/1.0`, in manual testing); part 2 (quality evaluations) next, on `main` (1.1.0.dev0) |
| 12 | Command panel (F1 / Ctrl+/): every command and the combinators in one panel (added 2026-12-21, for 1.1) | Planned; after Phase 11 part 2 |

A phase is **Done** only when its unit, API, latency and citation tests pass
(PLAN.md §8) and this file records the results.

## Phase 0 checklist

- [x] Project layout, `pyproject.toml`, `.gitignore`, `.env.example`
- [x] Settings and API key loading (`config.py`)
- [x] Parser: case, colons, quotes, `>` / `&&` / `;`, references `[1.2]`, `[1-3]`, `[*]`, `#3-#7` (`syntax.py`)
- [x] Output model, numbering and references, `combine()` with citation renumbering
- [x] Renderer (rich and plain), streaming, Sources footer, citation checks
- [x] Command registry, argument binding, catalog of all commands with help text and examples
- [x] Executor: failsafe, `&&` / `;` / `>`, subject resolution, `Invalid reference`, cost guard
- [x] `help`, `help <command>`, `help combinators`, `help examples`; `exit`
- [x] Style templates and answer-schema framework
- [x] Guidance: plain-English patterns with confirmation, typo suggestions, next-step suggestions
- [x] Shell: banner, tagline, prompt, history, completion, syntax hints, one-shot `-c`
- [x] Usage log
- [x] Tests: unit, latency, citation; ruff clean

## Log

### 2026-12-19

- Planning: PLAN.md, FUTURE_SCOPE.md and the challenges document agreed with
  the user. Decisions: workflows instead of agents; no chat mode (plain
  English input, next-step suggestions and completion instead); sessions
  independent of paths with merge and link; five default feeds checked live.
- Reference documents written: `docs/REPO_STRUCTURE.md`, `docs/API_FLOW.md`,
  `docs/DATABASE.md`.
- Phase 0 started: project skeleton, settings, parser, output model,
  renderer and citation checks.

### 2026-12-20

- Phase 0 finished: registry and catalog of all 27 commands (2 built, 25
  planned with their phase), executor, help system, style templates,
  answer-schema framework, plain-English patterns, suggestions, completion,
  shell with banner and one-shot mode, usage log.
- **Test results:** 234 passed (`uv run pytest`), `ruff check` clean.
  - Unit: parser (all syntax forms and error cases), output numbering and
    references, executor (`>`, `&&`, `;`, failsafe, invalid references,
    fan-out, cost guard, not-built commands, exit), registry and help, every
    example line in help parses and binds, guidance patterns (22 phrasings),
    completion, rendering (rich and plain), AI schema retry, settings.
  - Latency: parse ~0.04 ms; `help` render ~2 ms; process start to `help`
    printed under 1 s (best of 3).
  - Citation: Sources footer always shown when citing; `[S#]` markers checked
    in every block type; uncited output withheld by the executor.
  - API: not applicable in Phase 0 (no external calls yet).
- Bug found by the tests and fixed: `help combinators` showed `[S1]` as an
  example and the citation check withheld the page; it now shows `[S#]`.
- Bug found by manual run and fixed: interactive mode crashed outside a real
  Windows console (Git Bash, piped input); the shell now falls back to plain
  line input.
- Not yet verified by hand: the full-screen prompt features (tab completion
  pop-up, syntax-hint toolbar) in a real terminal. The completer and hint
  logic are unit-tested; the user should try `uv run vectorscout` in
  Windows Terminal or the VS Code terminal.

## Phase 1 checklist

- [x] `storage/db.py`: lazy connection, pragmas, `transaction()` with `BEGIN IMMEDIATE`
- [x] `storage/migrate.py`: numbered migrations, checksums, backup before migrating, rollback on failure
- [x] `0001_core.sql`: workspace tables per `docs/DATABASE.md` §4 (adopts the Phase 0 `usage_log`)
- [x] Repositories: `app_state`, `paths`, `sessions`, `usage` (the only SQL in the app)
- [x] `workflows/workspace.py`: paths, sessions, notes, pins, recall; the Recorder
- [x] Commands: `path create/list/merge/restore`, `switch` (picker, name, `switch > [n]`),
      `session new/open/list/show/rename/delete/merge/restore/link/unlink`, `note`, `pin`, `recall [all]`
- [x] Executor records every line with a recorded command through one recorder; automatic date-named session
- [x] Active path and session survive restarts; `session open` restores references
- [x] Prompt shows `[path / session]`; completion offers path and session names
- [x] Tests: unit, latency; ruff clean

## Phase 2 checklist

- [x] Tests moved into `tests/unit`, `tests/api`, `tests/latency`, `tests/citation`
- [x] `0002_documents.sql`: sources (9 defaults), `host_limits`, `fetch_log`, documents, identifiers,
      `path_documents`, chunks with FTS5 and sqlite-vec vectors, the 24-hour search memo
- [x] sqlite-vec loaded on every connection; clear error if this Python's SQLite cannot load extensions
- [x] `fetch/`: persisted per-host limiter (atomic across processes, one connection per host, stale
      in-flight recovery), HTTP client (conditional requests, 429/503 with `Retry-After` or exponential
      backoff, fetch log), normalizing, scheduler
- [x] Adapters: arXiv API and RSS, Semantic Scholar search, Hugging Face Daily Papers
- [x] `FetchPipeline.search_papers` (providers in parallel) and `poll_due` (paper feeds; blogs in P4)
- [x] `knowledge/`: chunking, fastembed embeddings (lazy, background preload, keyword-only fallback),
      hybrid retrieval with reciprocal rank fusion, `KnowledgeAPI`
- [x] `ai/`: prompts with numbered evidence, `SearchSummary`, `AIClient` (structured outputs, prompt
      caching, effort per tier, one retry with the reason, refusal fallbacks on mid tier, usage log)
- [x] Sentence-level citation checks; a rejected answer is never shown, not even inside an error
- [x] `search` workflow and command; path merge carries documents; `path list` shows document counts
- [x] Tests: unit, API (recordings), latency, citation; live smoke test on demand; ruff clean

## AI provider switch (between Phases 2 and 3)

- [x] `VECTORSCOUT_AI_PROVIDER` setting: `gemini` (default) or `claude`; per-provider default models;
      unknown values refused at start-up with the choices
- [x] `AIClient` made provider-neutral; backends in `ai/providers/` (`gemini.py`, `claude.py`) return one
      `Reply` shape; retry, checks and usage log shared
- [x] Gemini backend: JSON-schema output, small thinking per tier, finish reasons and errors mapped,
      SDK not imported without a key
- [x] `.env` created (git-ignored) with `GEMINI_API_KEY=` for the user to fill in; `.env.example` updated
- [x] Tests: Gemini backend API tests with a fake `generate_content`; Claude tests kept
- [x] Live test with the user's Gemini key: Gemini 2.5 is closed to new keys (404), so defaults moved to
      `gemini-3.5-flash-lite` / `gemini-3.5-flash`; live search passed with a cited summary
- [x] **End of the app (Phase 11):** a `key` command stores keys in the OS keyring (built 2026-12-21)
- [ ] Remove the development key from `.env` once the owner has run `key set gemini` (the owner's step)

## Phase 3 checklist

- [x] `0003_concepts.sql`: `concepts` (QID or provisional `vs:` IDs, origin, citation CHECKs), `aliases`,
      `mentions`, `ai_decisions`, `concept_vectors`, `concept_lookups`, `chunks.linked_at`, Wikimedia host limits
- [x] Bundled seed dictionary built by `scripts/build_concepts.py` from Wikidata (CC0) and Wikipedia
      redirects: 555 concepts, 3978 aliases, 48 KB; installed on first use, upgraded when its version changes
- [x] Aho-Corasick dictionary (pyahocorasick): whole words, longest match, exact-case acronyms, plurals,
      generic words never linked; weak matches need an AI context
- [x] Disambiguation: embedding similarity against "label: description" vectors with a margin; close
      calls batched into one small-model call (≤ 12) and cached forever
- [x] Acronym definitions add aliases or provisional concepts; provisional concepts merge into canonical
      ones (mentions and aliases move); unbacked provisional concepts are deleted
- [x] Wikidata and Wikipedia adapters through the fetch pipeline: unknown search topics looked up in the
      background, accepted only if named like the topic and about AI; misses retried after 30 days
- [x] Wikimedia 2026 limits: 1 request / 6 s without a contact, 1 / s with `VECTORSCOUT_CONTACT`;
      compliant user agent; a search waits at most 3 s for a lookup
- [x] `search` links concepts in the path's chunks and reports "N concepts recognised (k new)"
- [x] `recall` resolves a name to a concept (exact, singular, fuzzy) and matches its other names as whole words
- [x] Phase 1 tests carried here: concepts are shared by every path; the schema rejects concepts without a source
- [x] Tests: unit, API (recordings), latency, citation; ruff clean

## Phase 4 checklist

- [x] `0004_feeds.sql`: source weights, `document_sources` (every source that carried a document, first
      seen, upvotes), `stories` / `story_documents` (one story per document, cached cards),
      `robots_rules`, `documents_by_fetched`
- [x] Feed adapter (feedparser: RSS, Atom, malformed feeds), WordPress REST adapter, feed discovery
      (`<link rel="alternate">`, common paths, presets for sites without advertised feeds)
- [x] robots.txt per RFC 9309 (2xx rules apply, 4xx allow, 5xx try later), cached 24 h, Crawl-delay
      honoured; checked for websites only, not documented APIs
- [x] `poll_due`: hosts in parallel (≤ 4), each host's sources in turn, conditional requests,
      Cache-Control max-age with a 1 h floor, 429 backoff; database written on the main thread
- [x] Feed items stored keyword-indexed only; vectors made on first use (opening chunk for grouping,
      all chunks when linked to a path); chunked text capped at 3000 words
- [x] Stories: cosine ≥ 0.90 same story, 0.80–0.90 marks an update to an earlier story; ranking without
      AI (sources, weight, upvotes, recency) with at most 2 stories per source in the shortlist of 8
- [x] One batched small-model call writes cards for shortlisted stories without one; cards cached per
      story and never paid for twice; invented or missing IDs rejected and asked again
- [x] `scan` (48 h, 3–5 cards, High/Medium first), `focus "<topic>"` (7 days, topic and its concept's
      names, arXiv lists included, never padded), `scan week` reported as planned for Phase 10
- [x] `source add` (discover, show the latest titles, confirm, follow), `source list`, `source remove`;
      `source` is not recorded in sessions
- [x] `search` links stored posts that name its topic into the path
- [x] arXiv-list-only papers unused for 30 days are pruned at each scan
- [x] Tests: unit, API (recordings), latency, citation; a test guard blocks real network access; ruff clean

## Phase 5 checklist

- [x] `0005_graph.sql`: `concept_edges` (accepted / pending / rejected), `edge_evidence` (source URL required),
      `graph_builds`, `concept_importance`, `path_concepts`, `entry_concepts`
- [x] Bundled evidence `data/graph.json.gz` (34 KB) from `scripts/build_graph.py`: 582 Wikidata statements,
      32,712 article links and 2,105 lead links between the 548 bundled concepts with an article; 61 dates
- [x] Scoring: Wikidata statements, lead links, RefD (direction only), dates against newer-to-older links;
      accepted only with a statement and a lead link, uncertain ones wait for the AI; cycles made uncertain
- [x] Installed on first use (2.3 s, once per database and per new bundle); decided links survive upgrades
- [x] Concepts outside the bundle built online from two Wikimedia requests and scored against the bundle
- [x] AI check "A first, B first or neither": batched (≤ 20 pairs), level by level, at most 3 calls a run,
      mid tier, each answer cached forever; without AI only structural links show
- [x] Learning order, cycle removal, redundant links, depths (plain Python)
- [x] Concept importance per domain for `core` (hierarchy and concepts whose lead names the domain)
- [x] Gold set: 54 concepts, 211 prerequisites (drafted by Claude, reviewed by the user 2026-12-20)
- [x] Tests: unit, API (recordings), latency, citation, evaluation; ruff clean

## Phase 5b checklist

- [x] Literature search; hybrid chosen by the user (structure + AI proposals; research only for unknown concepts)
- [x] `0006_ai_proposals.sql`: `verified_by = 'ai_proposal'`, evidence `ai_proposal` / `ai_research`,
      `ai_decisions` kind `concept_links` (tables rebuilt; data, ids and cascades kept; tested on a filled database)
- [x] `links` template (mid tier, no evidence rules) and `ConceptLinksBatch` schema; `links_sourced` for research
- [x] One proposal call a run: the concept and up to 5 direct prerequisites; answers kept per template version
- [x] Names resolved without network (article titles, redirects, dictionary, "(qualifier)" dropped);
      unresolved names kept with their role
- [x] Combining rules (agree, model only, reversed, related settles a guess, decided links final)
- [x] No check for concepts with a proposal (it lowered precision); concepts without one checked as before
- [x] Unknown concepts researched from the Wikipedia lead and stored sources, cited; uncited items dropped
- [x] Tests: unit, API (Claude request shape), citation, live evaluation, live end-to-end; ruff clean
- [x] Step 2: related-concepts gold set (39 concepts, drafted by Claude, reviewed by the user 2026-12-20: all kept as related); structural
      related links cut to each concept's 2 closest by the Wikipedia Link-based Measure; proposals hide unnamed ones;
      links template v3 (related "typically 4 to 8")
- [x] The user reviewed the gold set (`tests/eval/gold/prerequisites.json`, 2026-12-20): no changes

## Phase 6 checklist

- [x] `workflows/maps.py`: `foundation` tree (direct prerequisites [1], theirs [1.1], in learning order), a
      learning-order line, `--all` with suggested links marked; `core` (top 6); `jargon` (three groups, one numbering)
- [x] One-line meanings from Wikidata descriptions and the model's stored reasons: no AI call of its own
- [x] Every node and term cites its source ([S#] to Wikidata, Wikipedia or the web page)
- [x] Drill-down by concept ID (`Item.concept_id`, saved with session outputs); ambiguous names → a picker
- [x] Progress lines before each slow step (Wikimedia build, proposal, research, check)
- [x] Line-by-line reveal in a terminal (≤ 0.4 s); plain output unchanged
- [x] Fix: without AI credentials the map showed nothing; now the structure, with a note
- [x] Tests: unit, latency, citation; ruff clean

## Phase 7 checklist

- [x] Migration 0007: `output_cache`, `nl_translations`, `concept_intros`
- [x] One engine (`workflows/concept_commands.py`) for `isolate`, `learn`, `explain`, `deep`, `working`, `compare`,
      `ask`; handlers in `commands/concept.py`
- [x] Evidence without AI: the concept's Wikipedia introduction (fetched once, stored) and the library-wide
      passages that mention it most; plain text and `ask` search the active path
- [x] No evidence → a note and a `search` suggestion, no AI call
- [x] Answer schemas and checks per command (citations and shape); one retry, then nothing is shown
- [x] Shared output cache keyed by concept, refreshed when the evidence changes; `--refresh`
- [x] Single-concept commands mark the concept `learning` in the active path
- [x] Drill-down (`learn > [1]`), chains (`learn x > working`) and ranges (`isolate > [1-2]`)
- [x] Plain-English AI translation: one small call when no pattern matches, validated, remembered, proposed
- [x] Tests: unit, latency, citation; ruff clean
- [ ] Not built (moved later): the cost guard's count of saved answers; a check that cited passages support
      their sentences; skipping confirmation for often-accepted translations

## Phase 8 checklist

- [x] Migration 0008: `teach_runs` (per path; plan with skips, position, status)
- [x] `teach <concept> [--direct] [--restart]`; `continue` (alias `next`), `skip`, `stop` as commands
- [x] Plan from the confirmed graph (as `foundation`): direct foundations plus one level, at most 6, learning
      order, minus those already learned in the path
- [x] Lesson 1 (definition and picture) with the foundation list; one lesson per foundation tied to the main
      concept and building on earlier lessons; main lesson naming the foundations each part builds on; recap
- [x] One cached mid-tier call per lesson through the Phase 7 engine (evidence, checks, citations); skipped
      lessons never written; resuming and restarting replay saved lessons for free
- [x] Progress: `learning` when shown, `learned` when the user moves on (lesson 1 does not count)
- [x] A failed lesson call leaves the course where it was
- [x] Tests: unit, latency, citation; ruff clean
- [ ] Hand-reviewed evaluation runs (RAG, attention, LoRA): need live model calls, waiting for the user's OK

## Phase 9 checklist

- [x] Migration 0009: `generated_docs`
- [x] `doc` in every form of PLAN.md §3.11: this line's outputs, the last output, `#a-#b`, `pinned`,
      `session [journal] [name]`, `path`; optional title; files never overwritten; the path is printed
- [x] Typst template with a layout per output type; text passed as data; contents page; bibliography
- [x] Study notes (concept groups, foundations first, duplicates merged, notes with their concept, path labels)
      and journal (days, times, commands typed); failed lines left out
- [x] Concept maps and timelines (matplotlib); images from cited sources through the fetch layer, cached,
      captioned; missing or broken images left out and reported
- [x] Tests: unit, API, latency, citation; ruff clean
- [ ] Figures from arXiv's HTML pages (not built; see the log)
- [x] Review fixes from `/code-review` (six findings) and a dead-code sweep; see the log

## Phase 10 checklist

- [x] `expand`: papers, posts, the Wikipedia introduction and library-wide passages → one explanation that
      cites at least three different sources
- [x] `archive`: older, widely cited papers (Semantic Scholar year and citation filters) and Wikidata-dated
      key concepts → milestones in time order, periods checked against what they cite
- [x] `whatif`: known concepts in the idea (no AI), searches for the idea and pairs of its concepts, one
      Tavily search with a key → related work, a cautious status, what was searched
- [x] `scan week`: the week's stories grouped into trends (vectors, no AI) → what is changing per trend
- [x] Searches reused for 24 hours; answers cached by evidence; no evidence or no trend means no call
- [x] `key` listed as planned for Phase 11 (never recorded in a session)
- [x] Tests: unit, API, latency, citation; ruff clean
- [x] Live, hand-checked runs: `expand`, `whatif`, `scan week` answered and checked against the stored
      sources; `archive` correctly made no call while Semantic Scholar's public pool refused (429); a real
      `archive` answer waits for a quieter pool or a free `SEMANTIC_SCHOLAR_API_KEY`
- [x] Trend threshold measured on a real week (complete linkage at 0.80)
- [x] `whatif` search planning and one bounded broader round (the live run showed the fixed searches
      missing related work)

## Phase 11 checklist

- [x] `key set|remove|status` (gemini, claude, tavily, semantic_scholar) in the OS keyring, asked without
      echo, used at once; the environment and `.env` win; never shown, logged, recorded or kept in history
- [x] A typed line that looks like a key is refused before parsing, translation or history
- [x] `vectorscout --usage [DAYS]`: calls, tokens and estimated cost per model template
- [x] Offline behaviour: every command explains, none crashes or waits long; one "offline" line for feeds
- [x] Packaging: wheel with data files, clean-install smoke test, no `.env` in the source archive
- [x] End-to-end scripted research session test
- [ ] Quality against simple baselines: retrieval, linking, `scan` ranking, `teach` (prerequisites done in P5)
- [ ] Owner: move the development key into the keyring, then remove it from `.env`

## Phase 12 checklist (planned, for 1.1)

- [ ] The keys checked in Windows Terminal, the VS Code terminal, macOS Terminal and iTerm2 (F1, Ctrl+/)
- [ ] `shell/panel.py`: every command (syntax, one-line explanation, cost, planned), the combinators and the
      references, from the same registry and examples as `help`
- [ ] Filter by typing; Up/Down/PgUp/PgDn; Enter inserts the syntax without running it; Esc restores the line
- [ ] Toolbar hint `F1: commands` on an empty line; `help` and `help combinators` name the key
- [ ] Plain mode, one-shot mode and the plain prompt unchanged (`help` only)
- [ ] Tests: panel equals help, filter, insert/escape, nothing recorded or counted; opens in < 100 ms
- [ ] README: the key in "Using the shell"

## Next: Phase 11 part 2 (quality evaluations against baselines)

### 2026-12-20 (Phase 1)

- Built the storage layer, migration 0001, the workspace workflow and the
  six workspace commands; the usage log now writes through
  `storage/repos/usage.py` into the shared database.
- **Test results:** 281 passed (`uv run pytest`), `ruff check` clean.
  - Storage (9): fresh schema and pragmas, no gaps in numbering, idempotent
    re-run, Phase 0 database adopted with an exact backup, edited migration
    refused, CRLF-safe checksums, failed migration rolled back, nested
    transactions, schema constraints (unique active names, archived needs a
    date, JSON checks, foreign keys).
  - Workspace (33): create / duplicates / bad names / missing path; switch by
    name, reference and picker; restart restores path and session; every
    line and chain step recorded in order with outputs and sources; date
    session created only by recorded lines; failed, partial, withheld and
    parse-error lines marked; plain-English lines keep typed and run text;
    a session that switches paths records the right path per entry and
    step and links both; reopening a session restores references; show,
    list (scoped and all), rename, delete; manual links never downgraded;
    pins and `#n` ranges; session merge keeps time order, notes, pins and
    links, and restore is exact; path merge keeps every session link, and
    restore is exact; deleting a merged session restores its originals;
    recall scoped to the path and across all sessions, matching output
    text, ignoring failures, treating `%` literally; times shown in local
    time; saved outputs round-trip with sources and numbering.
  - Latency (5) with 20 paths, 10 sessions, 200 entries: `switch` ~0.25 ms,
    `session list all` ~0.6 ms, `path list` ~0.7 ms, `session show` ~1.1 ms,
    `recall all` ~1.2 ms (budget 100 ms). Start-up to `help` still under 1 s.
  - Citation: user text shown back (notes, typed lines) can never pass as a
    citation marker (`[S1]` → `(S1)`); withheld outputs are not stored.
- **Phase 1 tests moved to the phase that creates their tables** (PLAN.md
  lists them under Phase 1, but DATABASE.md puts those tables later):
  - path merge deduplicates documents, isolation of documents between
    paths, and "the schema rejects documents without a source" → Phase 2
    (`path_documents`, `documents`);
  - shared concepts visible in every path, and "the schema rejects concepts
    without a source" → Phase 3 (`concepts`);
  - merged learning progress → Phase 5 (`path_concepts`).
- Bugs found by tests and fixed: the migration backup was taken after the
  ledger table was created (not an exact copy); confirmations such as
  `Noted as #2` replaced the last output, breaking `[n]` references; the
  `stopped` step status reached the database before being mapped to
  `failed`.
- Not yet verified by hand: the arrow-key picker for `switch` in a real
  terminal (uses prompt_toolkit's `choice`; the numbered fallback and the
  scripted picker are tested).

### 2026-12-20 (Phase 2)

- Built the fetch pipeline, the Knowledge API (documents, chunks, vectors,
  retrieval), the AI client and `search`. New dependencies: httpx,
  anthropic (2.23), sqlite-vec (0.1.9), fastembed (0.10).
- **Test results:** 369 passed, 1 skipped (the live test), `ruff check`
  clean. New or changed:
  - Unit (311 in the folder): fetch core 16 (canonical URLs, arXiv IDs,
    dates, user agent, `Retry-After`; arXiv starts ≥ 3 s apart; one
    connection per host across two shells; crashed in-flight requests
    recover; backoff doubles, caps at 6 h, resets on success; **limiter
    holds across two real processes**; scheduling floors), documents 15
    (stored once with chunks, index and vectors; deduplication by
    identifier, URL and content; identifiers merged; **isolation between
    paths**; **path merge deduplicates documents and restore is exact**;
    **schema rejects documents without a source**; all-or-nothing store;
    delete cascades to the index and vectors; keyword-only fallback;
    ranking; safe FTS queries; chunk overlap), search 13 (end to end
    through the shell), storage 10 (migration tests now follow the number
    of migrations; Phase 1 → 2 upgrade with backup).
  - API (31): providers 17 on recorded responses (arXiv search, empty
    weekend arXiv RSS, Hugging Face Daily Papers, Semantic Scholar 429)
    and labelled hand-written samples (arXiv RSS with items, Semantic
    Scholar 200): request shape, key header, 3-second gap, 429 and 503
    backoff, timeouts, network errors, HTTP 500, conditional polling with
    304, pausing after five failures. AI client 14: request contract,
    strict schema, stable cached system block, retry with the reason,
    second rejection, unknown citations, invalid JSON and truncation,
    refusal, mid tier with fallbacks, usage rows, missing credentials (the
    SDK is not even imported).
  - Citation (10 new): every summary sentence cited and listed; every
    paper has an arXiv ID or DOI and a URL; arXiv links are abstract
    pages, never PDFs; adapters drop uncitable papers; sentence splitting.
  - Latency (2 new) with 600 stored papers, network and model faked: cold
    search overhead well under 1.5 s; warm search ~5 ms (budget 1 s).
- **Live smoke test** (`VECTORSCOUT_LIVE=1`, run twice): real arXiv returned
  25 papers with abstract-page links; Semantic Scholar's shared public pool
  answered 429 every time today (reported, backed off, not asked again
  during the backoff); the embedding model downloaded once (66 MB, into
  `~/.vectorscout/models`). Cold search 3.8 s including the model load,
  warm 0.02–0.04 s. **No Claude call was made: this machine has no API
  credentials**, so the summary path was checked only with the fake API;
  the user should run the live test once with credentials.
- Bugs found by tests and fixed: backoff on a host with no limiter row
  never counted up; the "Summary not shown" message quoted the rejected
  uncited sentence (a withheld answer leaked through the error); importing
  the Anthropic SDK (3.5–4 s on this machine) happened even without
  credentials.
- Deferred, by design: `robots.txt`, `source add` discovery and blog
  adapters (Phase 4); the enrichment queue (embedding runs inline when a
  document is stored; concept linking and batched AI enrichment join in
  Phases 3–4); streaming results "as they arrive" (the summary is one
  short call; revisit with Phase 7's longer answers).

### 2026-12-20 (Phase 3)

- Built concept linking. New dependencies: rapidfuzz (4.0.1), pyahocorasick (2.3.1).
- **Test results:** 431 passed, 1 skipped (the live test), `ruff check` clean.
  - Unit (334 in the folder): concepts 18 (seed install, whole-word and exact-case matching, plurals,
    generic words, weak hits need context, shared names by context, close calls batched and cached,
    acronym definitions with matching initials, a known long form gaining a new acronym, provisional
    concepts merged into known ones, documents stored before Phase 3 linked later, name resolution by
    acronym, plural and typo, concepts shared by every path); search +1 (concepts linked, no lookup for a known topic); recall +1
    (`recall "RAG"` finds "retrieval-augmented generation", not "average").
  - API (13 new, on recorded Wikidata and Wikipedia responses and a real Wikimedia 429): recordings
    parse; limits follow the policy with and without a contact; an unknown AI name becomes a canonical
    concept with its redirects as aliases; a name is looked up once; people, places and a paper with the
    same name are refused; 429 is reported and backed off; an unknown topic becomes provisional only if
    the sources use it; close calls go to the AI in one batch and are remembered; an invented ID is
    rejected and asked again; without AI, close calls stay unlinked.
  - Citation (5 new): every seed concept links to Wikidata (most also to Wikipedia); the schema rejects
    concepts without a source; provisional concepts are backed by their documents and removed when those
    disappear; every mention points at a stored chunk and a live concept.
  - Latency (2 new): linking under 20 ms per document (measured 8.9 ms on the real 8-paper arXiv
    recording: 124 mentions, 0 close calls); seed load 178 ms and dictionary build 45 ms on first use.
- Problems found and fixed: broader Wikipedia redirects resolved seed terms to the wrong article (Adam →
  SGD); a merge did not rebuild the dictionary (alias count unchanged); Wikimedia answered 429 to rapid
  requests without a contact (now 6 s apart); real abstracts linked "precision", "optimal", "test"
  (added to the generic words).
- **Live test** (`search "speculative decoding"`, Gemini): passed with 25 arXiv papers, a cited summary
  and 46 concepts recognised (5 new); cold 5.3 s, warm 1.3 s. Two earlier attempts failed only because
  arXiv answered 429 and then took 28 s per request (over the 15 s timeout) on a Sunday; the app
  reported it and carried on. Semantic Scholar's shared pool answered 429, as usual without a key.

### 2026-12-20 (Phase 4)

- Built feeds, `source`, `scan` and `focus`. New dependencies: feedparser (6.0.14), numpy.
- **Test results:** 482 passed, 2 skipped (the two live tests), `ruff check` clean.
  - Unit (374 in the folder): feeds 24 (RSS, Atom, malformed and non-feeds, items without links, item
    cap, WordPress, discovery, robots.txt rules, polling intervals, robots cache, disallow, 5xx, 429
    backoff, story grouping and updates, title fallback, ranking diversity, document sources, vectors on
    first use, pruning); scan 16 (cold scan cards and sources; a warm scan sends no requests and makes
    no AI call; no credentials; one story per document; focus filter, no padding, alias match; source
    add, decline, robots refusal, no feed, remove, not recorded; `search` adds posts).
  - API (4 new): story cards with the Gemini schema and caching; an invented story ID is asked again;
    failed answers are not saved; Claude.
  - Citation (4 new): every card shows its URL, source and date; no card without a stored document;
    arXiv items link to abstract pages; `focus` follows the same contract.
  - Latency (3 new): cold scan over 600 arXiv-list papers adds 0.63 s and embeds fewer than 40 chunks;
    warm scan under 3 s; `source add` under 5 s.
- Measured: local embedding runs at 19–21 chunks a second on this CPU, which is why feed items are not
  embedded when stored.
- Problems found and fixed: a planned-command test ran a real `scan` against live sites (now an
  offline shell and a network guard); time windows used SQLite's clock, so tests would drift (now the
  workflow's clock); Hugging Face papers carry old arXiv dates (a paper counts as recent when a curated
  source first carried it in the window); Hugging Face papers dominated the ranking (smaller upvote
  weight, at most 2 stories per source).
- **Live test** (`scan`, Gemini, real feeds): passed. 9 of 9 sources checked, 190 new items, 65 stories
  in 48 h, 65 chunks embedded; cold 20.0 s including the model load (budget 30 s); a second scan sent
  no requests. Gemini accepted the nested card schema. MarkTechPost's robots.txt answers 403, which
  RFC 9309 treats as "allow".

### 2026-12-20 (Phase 5)

- Built the prerequisite graph. No new dependencies.
- **Test results:** 521 passed, 4 skipped (live tests), `ruff check` clean.
  - Unit (25 new, `test_graph.py`): link mapping (shared names, plurals in leads), statements and dates,
    RefD direction, accepted / pending / none, dates against newer concepts, evidence both ways, cycles
    made pending, learning order, redundant links, depths, domain members and ranking, install with
    evidence, decided links kept across a new bundle, an AI answer reversing or rejecting a link,
    relations, core concepts, one batched check remembered, no AI, the per-run cap.
  - API (4 new, recorded Wikidata statements and Wikipedia links for Kolmogorov–Arnold networks):
    recordings parse; built once from two requests; checked level by level; a failed build is reported.
  - Citation (4 new): every link has evidence with a Wikidata or Wikipedia URL, a confidence and a
    consistent state; shown links point at referenced concepts; the schema rejects a link without a source.
  - Evaluation (4 new + 1 live): on the 50 gold concepts that have articles (four have none: self-attention,
    PEFT, DPO, chain-of-thought prompting).
  - Latency (2 new): install 2.3 s once (budget 5 s); a cached `prerequisites` read 2 ms (budget 50 ms
    inside `foundation`'s 300 ms first frame).
- **Evaluation** (precision P and recall R against the draft gold set, direct prerequisites):

  | Evidence | P | R |
  | --- | --- | --- |
  | Wikidata statements (accepted + uncertain) | 0.58 | 0.16 |
  | Wikipedia lead links (all uncertain) | 0.24 | 0.38 |
  | RefD alone (measured: right 1 time in 25) | 0.04 | 0.30 |
  | Combined, accepted without AI | 0.68 | 0.13 |
  | Combined, accepted + uncertain (the ceiling for the AI check) | 0.27 | 0.46 |
  | Combined after the AI check (live, mid tier, 297 links in 15 calls) | 0.39 | 0.45 |

  Reading the AI's extra links by hand, most are reasonable but missing from the draft gold set
  ("deep learning" before "transformer", "attention" before GPT); about one in eight is wrong
  ("gradient descent" before "machine learning"). The gold set needs the user's review before these
  numbers mean much.
- Problems found and fixed: RefD alone accepted 30 links per concept at 4 % precision (now only a
  direction nudge); leads missed plurals ("multilayer perceptrons"; leads rebuilt, 28 requests);
  `related_to` for every one-way link made install 4 s and the database 10 MB (now only mutual links:
  2.3 s, 6 MB); checking every uncertain link two steps away meant 86 questions for "transformer" (now
  level by level through accepted links); `core` ranked "machine learning" inside "computer vision" (now
  members whose own lead names the domain); the small model answered the same batch differently on
  repeated runs (now the mid tier: three identical runs).
- **Live tests:** the evaluation above, and `test_live_graph`: Kolmogorov–Arnold networks built online in
  7.6 s (two Wikimedia requests, no contact set) and checked: multilayer perceptron, activation function,
  artificial neural network before it; "transformer" settled after 63 checks over two runs (53, then 10),
  ending with attention, LSTM, RNN, deep learning before it; a cached read 2 ms.
- Not found by any source: positional encoding and softmax before the transformer (no lead names them).
  `teach` (Phase 8) and the user (`verified_by = 'user'`) can add such links later.

### 2026-12-20 (Phase 5b, step 1)

- Literature search (prerequisite learning is open research: RefD, PREREQ, LectureBank / VGAE, LLM
  studies). Published work found an LLM asked directly competitive with trained classifiers, and
  retrieval did not reliably help for well-known concepts; RefD alone measured 0.04 precision here. The
  user chose the hybrid. Provider web search dropped: Gemini's grounding requires showing Google's Search
  Suggestions widget, which a terminal cannot render. LectureBank has no stated licence: not bundled.
- Built the proposal step. No new dependencies. Migration 0006 (the planned cache migrations move to
  0007–0009).
- **Test results:** 538 passed, 5 skipped (live tests), latency 17 passed, `ruff check` clean.
  - Unit (12 new in `test_graph.py`): agree / model only / reversed / decided links untouched / related
    links once and settling a guess / a foundation answer outweighing a related one / reinstall keeps
    proposals / name resolution with qualifiers / one call for the concept and its prerequisites, kept per
    template version / no check for proposed concepts / unknown concepts with and without evidence,
    uncited items dropped.
  - API (1 new): proposals through the Claude backend (structured output, no tools); the KAN check test
    now covers research from the recorded Wikipedia lead.
  - Citation (1 new): proposed links cite `ai:<model>`, researched links the page they cite.
- **Evaluation** (live, Gemini 3.6 Flash, mid tier; same draft gold set, 50 concepts, 196 direct links):

  | Stage | Shown | P | R | F1 |
  | --- | --- | --- | --- | --- |
  | Structure, accepted (Phase 5) | 37 | 0.68 | 0.13 | 0.21 |
  | Proposals alone (template v2) | 141 | 0.74 | 0.53 | 0.62 |
  | **Structure + proposals (shipped)** | 153 | 0.68 | 0.53 | 0.60 |
  | + the Phase 5 check on what is left (v1 run; not shipped) | 270 | 0.43 | 0.59 | 0.49 |

  9 proposal calls for 50 concepts; 0 unknown; 20 foundation names not in the dictionary (Bellman
  equation, covariance matrix…). Of 25 sampled links outside the gold set, about 21 look right by hand;
  the doubtful ones are broad fields ("deep learning" before GAN) and one reversed ("vanishing gradient
  problem" before RNN). Template v2 ("typically 3 to 8", components included) raised recall from 0.48.
- Problems found and fixed: Wikipedia-style names with a qualifier did not resolve ("Transformer (deep
  learning architecture)"); a proposal against structure's guessed direction left the link stranded
  once the check no longer ran (now reversed); a "related" answer left structure's guess pending (now
  rejected), and then blocked a later foundation answer from the other concept (foundation answers win).
- **Live end-to-end** (`test_live_graph`): KAN built online in 10 s and proposed; "transformer" settled in
  three runs (1 proposal call + 13 checks, then 3 proposals, then nothing), now with softmax, layer
  normalization and matrix multiplication before it; positional encoding still missing; cached read 3 ms.
  In one run the model filed multilayer perceptron as an alternative to KAN, not a foundation.

### 2026-12-20 (Phase 5b, step 2)

- Related concepts measured for the first time (gold set `tests/eval/gold/related.json`: 39 concepts, 222
  links; a concept's own prerequisites excluded). "Related" here is what `jargon` shows: related links and the
  concepts that build on it.

  | Related concepts | Shown | P | R | F1 |
  | --- | --- | --- | --- | --- |
  | Phase 5: every mutual link (9,047 links) | 2,885 | 0.05 | 0.63 | 0.09 |
  | Link overlap (WLM) alone, top 5 per concept | 195 | 0.13 | 0.12 | 0.12 |
  | **Structure now: 2 closest mutual links by WLM (652 links)** | 183 | 0.25 | 0.20 | 0.22 |
  | AI proposals' related lists alone (v2) | 86 | 0.74 | 0.29 | 0.42 |
  | **Structure + proposals (v3, live)** | 185 | 0.52 | 0.43 | 0.47 |

  WLM is weak here because the in-links come only from the 548 bundled articles, not all of Wikipedia.
  Side effect: the installed graph has 3,227 links instead of 11,622; install 1.9 s (was 2.3 s), 2.8 MB
  (was 6 MB).
- **Test results:** 543 passed, 5 skipped (live), latency 17 passed, `ruff check` clean.
- Prerequisites with template v3 (live): structure + proposals P 0.71 R 0.54 F1 0.61 (v2: 0.68 / 0.53).
- The user reviewed the prerequisite gold set: no changes.

### 2026-12-20 (Phase 5b, search sources)

- The user asked for web search ("searching gives higher metrics"). Terms checked:
  - Gemini Grounding with Google Search: results may be shown only with Google's Search Suggestions to the
    user who asked, and may not be cached, analysed, learned from, or used to build an index or database
    (aistudio.google.com/docs/terms). Storing graph links derived from it is not allowed, in any interface.
  - Google Custom Search JSON API: closed to new customers; ends 2027-01-01.
  - Brave Search API: storing results needs a custom plan. Tavily: licence for internal business use;
    storage not addressed. Exa: terms not readable here.
  - Claude web search: no storage restriction found in the docs; citations required when shown; $10 per
    1,000 searches plus tokens; no free tier; structured output cannot be combined with it in one request.
- **Experiment** (live, 50 gold concepts, Gemini mid tier, ~2.5k tokens in per call): the model given the
  concept's full Wikipedia article (cited answers) against the proposals without search:

  | Prerequisites / related | P | R | F1 | related P | R | F1 |
  | --- | --- | --- | --- | --- | --- | --- |
  | Structure + proposals, no search (shipped) | 0.71 | 0.54 | 0.61 | 0.52 | 0.43 | 0.47 |
  | Structure + Wikipedia-article answers | 0.53 | 0.45 | 0.49 | 0.31 | 0.34 | 0.32 |
  | Structure + both | 0.56 | 0.63 | 0.59 | 0.37 | 0.50 | 0.42 |
  | Structure + only links both agree on | 0.77 | 0.37 | 0.50 | 0.48 | 0.23 | 0.31 |

  Reading the article made the answers worse (the model copies what the article mentions, related or not;
  twice as many names it could not place). As in arXiv 2402.14293, retrieved text did not help for known
  concepts. Not yet tested: pages that state prerequisites outright (course syllabi, tutorials), which
  only a web search finds.
- **Decision: Tavily** (the user's choice). Its terms place no limit on storing Output; the free plan gives
  1,000 basic searches a month. Recorded as a solved challenge in VectorScout_Development_Challenges.md §2.2.
- **Built:**
  - `TAVILY_API_KEY` setting (never shown in a repr).
  - `HttpClient.post`: the same limiter, backoff and fetch log as GET; the key is sent only in a header.
  - `fetch/adapters/tavily.py`: basic search, 5 results, Wikipedia excluded; error statuses 401 and
    432–434 have plain messages.
  - `FetchPipeline.search_web`, at one request a second.
  - Research for an unknown concept now adds the search results as cited evidence, searched once.
  - Fixed: unsaved documents (the Wikipedia lead and web results) all shared citation ID S1; they are
    now numbered by URL.
  - Tests: `tests/api/test_tavily.py` (10). The full suite passes; ruff is clean.
- Not yet measured: no Tavily key is set in `.env` yet.
- Then planned (the user's requests): the research graph in LangGraph with our own nodes (PLAN.md §5 and
  Phase 5b step 4), and the usage display (PLAN.md §3.13).

### 2026-12-20 (Phase 5b, research graph and usage display)

- **Built:**
  - `workflows/concept_research.py`: LangGraph StateGraph with our own nodes (search → propose → refine once
    if fewer than 3 cited links resolve → combine). At most 2 searches and 2 calls. LangSmith tracing is
    forced off. LangGraph is imported only when research runs (1.4 s).
  - `shell/usage_bar.py`: bottom-right toolbar text, refreshed after each command. Each Tavily search is a
    `usage_log` row (`tavily-basic`). `help` explains the counts are local.
  - Tests: `api/test_tavily.py` (15), `unit/test_usage_bar.py` (6), live `test_live_research_graph`. The
    full suite passes; ruff is clean.
- **Live:** a Tavily search took 0.9 s with 5 results; research on KAN took 1 search, 1 call and 4.3 s.
- **A–D evaluation** (50 gold concepts; 109 searches and 109 calls; answers saved in the scratchpad):

  | Setup | P | R | F1 | related P | R | F1 |
  | --- | --- | --- | --- | --- | --- | --- |
  | A. structure + proposals (shipped) | 0.71 | 0.54 | 0.61 | 0.52 | 0.43 | 0.47 |
  | B. A + research with the Wikipedia lead | 0.60 | 0.62 | 0.61 | 0.41 | 0.49 | 0.45 |
  | C. A + research, Tavily only | 0.59 | 0.62 | 0.60 | 0.41 | 0.47 | 0.44 |
  | D. proposals + research, no structure | 0.61 | 0.61 | 0.61 | 0.41 | 0.42 | 0.41 |
  | research alone, Tavily only | 0.62 | 0.41 | 0.50 | 0.35 | 0.23 | 0.28 |
  | research alone, with the Wikipedia lead | 0.66 | 0.42 | 0.52 | 0.33 | 0.23 | 0.27 |
  | proposals ∩ Tavily research | 0.93 | 0.32 | 0.48 | | | |
  | Tavily research links not in the proposal | 0.29 | 0.09 | 0.14 | | | |

- **Decision (the user's rule):** Tavily + Gemini did not give higher precision, so Wikipedia stays.
  Research runs only for concepts the model does not know.

### 2026-12-20 (Phase 5b, confirmed view)

- **Decision (the user's):** keep the most precise rule. A link is confirmed when the model's proposal and
  Tavily research both name it; only confirmed links are shown by default, the rest on request (`--all`).
  Jev is not used (see VectorScout_Development_Challenges.md §2.3).
- **Built:**
  - `is_confirmed`, `repo.evidence_kinds`, and `confirmed_only` in `PrereqGraph`.
  - `GraphWorkflow.prerequisites(all_links=...)`.
  - Research for every viewed concept when a Tavily key is set: concept first, at most 3 a run; no more
    searches in a run after one fails.
  - Without AI, the structure is shown.
- **Bug found by the evaluation:** the model's "related, not a foundation" note was counted as support, so
  research naming the link later made it "confirmed". Only foundation notes (weight 1) count now.
  Precision went from 0.92 to 0.95.
- **Measured through the store** (saved answers, no new calls): P 0.95, R 0.32.
- **False-negative audit** of the confirmed view:

  | Share | Bucket |
  | --- | --- |
  | 33 % | confirmed |
  | 22 % | named by no source |
  | 13 % | named by the model only |
  | 7 % | named as related |
  | 6 % | model only + structure |
  | 6 % | structure only |
  | 5 % | research only + structure |
  | 5 % | research only |
  | 3 % | two hops away |

  Not an alias problem: names that did not resolve are concepts missing from the dictionary (logistic
  function, Bellman equation, prior probability).
- **Measured alternatives:** structure as an alternative second source (P 0.92, R 0.39); counting
  "part of" as a foundation changes nothing.
- **Tests:** 6 unit tests and 2 API tests added; the full suite passes.

### 2026-12-20 (Phase 5b, Stage B verifier experiment)

- **Why:** an outside review (pasted by the user) suggested that low recall comes from too few candidates,
  and proposed two stages: high-recall candidate generation (Stage A), then a verifier that types each
  candidate (Stage B). Our audit says candidates are not the limit: some source already names 78 % of gold
  links, but the confirmed rule shows 32 %. So the verifier is the part worth testing.
- **Already in place or not needed:** alias canonicalization (dictionary with aliases; no alias misses
  found), keeping edges and filtering only in the view, canonical IDs in the evaluation.
- **Design** (`tests/eval/test_stage_b_eval.py`):
  - Stage A: every concept any source links to a gold concept, ranked by support, capped at 20 per concept:
    784 pairs, reaching 147 of 196 gold links (75 %).
  - Stage B: one mid-tier call per ~30 pairs types each pair: unrelated, related peer, direct foundation,
    transitive foundation, implementation of, or the reverse.
  - Two arms: `notes` (the verifier sees each source's stored reason, page and Wikidata/Wikipedia evidence
    as numbered notes and names the ones it used) and `blind` (names and descriptions only).
  - About 55 calls, no Tavily searches: the earlier run's page text was not saved, only reasons and URLs.
- **Results** (54 calls; answers in `tests/eval/runs/2026-12-20/proposals.stage_b.json`):

  | View | Links | P | R | F1 |
  | --- | --- | --- | --- | --- |
  | confirmed view (shipped) | 66 | 0.95 | 0.32 | 0.48 |
  | Stage B with notes: direct | 170 | 0.65 | 0.57 | 0.61 |
  | Stage B with notes: direct + transitive | 339 | 0.41 | 0.71 | 0.52 |
  | Stage B blind: direct | 154 | 0.68 | 0.53 | 0.59 |
  | Stage B notes AND blind: direct | 137 | 0.72 | 0.51 | 0.59 |
  | confirmed OR (notes AND blind) | 150 | 0.73 | 0.56 | 0.63 |
  | one AI source, verifier says direct | 51 | 0.69 | 0.18 | |
  | one AI source, verifier says not direct | 75 | 0.29 | 0.11 | |
  | no AI source, verifier says direct | 32 | 0.31 | 0.05 | |
  | confirmed, verifier says not direct | 13 | 0.77 | 0.05 | |

- **Reading:**
  - The verifier lands where "show everything" was (0.71 / 0.54).
  - The notes did not help (0.65 with them, 0.68 blind); a verifier from the same model family is mostly a
    second sample of the same judgement.
  - It is informative only on one-source links (0.69 against 0.29), cannot find links no AI named, and
    should not veto confirmed ones.
- **Decision:** default view unchanged (the user's highest-precision rule). The verifier is recorded as an
  option to order suggested links (`--all`: likely 0.69 above unlikely 0.29), at about one cached mid-tier
  call per concept.
- **Documentation:**
  - `docs/CASE_STUDY_PREREQUISITES.md`: the whole project (purpose, planning, architecture, each phase) and the prerequisite story in depth, for interviews and talks.
  - All saved answers in `tests/eval/runs/2026-12-20/` (re-scored from there with no API calls).
- **Test clock fix:** four Phase 4 feed tests began failing today, on the committed code too.
  - Cause: a new source is due from SQLite's real clock, but the tests poll at a fixed fake time,
    2026-12-20 12:00 UTC. Once the real clock passed that time, nothing was due.
  - Fix: the `make_pipeline` fixture pins never-polled sources to a fixed past time. Production is unchanged.
  - Full suite green; ruff clean.
- Committed and pushed as 70fd12a. The case study now covers the whole project.

### 2026-12-20 (the user's review of the related-concepts answer key)

- **The review:** the related lists mixed true peers with other things:
  - umbrella fields (computer vision under CNN);
  - background theory (maximum likelihood estimation under KL divergence);
  - dated product releases (GPT-4, ChatGPT, DBRX, Stable Diffusion);
  - tasks, problems, datasets and broad fields.

  The user's boundary for true related concepts: siblings or alternatives,
  companions, and variants.
- **Measured** (saved answers, no API calls):

  | Related concepts, structure + proposals | Shown | P | R | F1 |
  | --- | --- | --- | --- | --- |
  | Draft answer key (222 links) | 185 | 0.52 | 0.43 | 0.47 |
  | Stricter key, 27 umbrella / background / product entries removed (195) | 185 | 0.47 | 0.45 | 0.46 |

  The model offers exactly these kinds of entries, so "right" or "wrong"
  loses information either way.
- **Typing considered, then deferred:**
  - First idea: label every related link with one of nine kinds in three
    groups, with a `related` command.
  - The user's decision: too big for now. Related concepts stay in one
    *related* category, and nothing is removed.
  - Typed relations are in `FUTURE_SCOPE.md`, with the reasons in
    challenges §2.4 and case study §5.8. The reasons: the kinds overlap,
    39 concepts are too few to measure nine kinds, Claude drafting them
    would add bias, and it would delay `foundation`.
- **Answer key:** `related.json` keeps all 222 entries; status set to
  reviewed. No code or prompt changes.

### 2026-12-20 (Phase 6)

- Built `foundation`, `core` and `jargon` (`commands/maps.py`, `workflows/maps.py`). No new dependencies.
- **Test results:** 599 collected; the full suite passed (live tests skipped); `ruff check` clean.
  - Unit (11, `test_maps.py`, through the real shell on the bundled graph, model faked):
    - without AI: the structural map, numbered, in learning order, with every node's concept ID;
    - default view confirmed links only, and `--all` adds the model-only link marked, with its reason;
    - drill-down follows the concept;
    - a built map makes no new model calls;
    - progress line before the model is asked;
    - unknown options and concepts explained;
    - `core` lists key concepts with sources;
    - `jargon` groups without repeats, numbered continuously, with the model's relation note;
    - the reveal is terminal-only, under 0.4 s and keeps one line per node;
    - concept IDs survive saving;
    - a 40-column terminal wraps inside its width.
  - Latency (3): cached `foundation`, `jargon` and `core` each under 300 ms.
  - Citation (3): every node or term cites a listed source with a URL; every listed source is cited.
- **Bugs found and fixed:**
  - **No AI credentials showed an empty map:** the app always builds an AI client, so "AI off" was never
    detected. The graph workflow now notices an unavailable model and shows the structure. It also
    skips web research then, so no Tavily credit is spent.
  - **The reveal dropped line breaks:** the whole map printed as one line. Found by the narrow-terminal
    test.
  - **Wikidata sources showed raw IDs:** sources were titled "Q85810444"; they now show the concept's
    name.
- **Live check** (`foundation transformer` on a fresh database):
  - The run used the development keys from `.env`; I had meant it to run without AI. Cost: 7 Gemini
    calls (about 12,000 tokens) and 3 Tavily searches.
  - First run (model only): 2 calls, the proposal 26 s and a check 31 s; 59 s in all. It showed 2
    confirmed links and "22 more suggested".
  - Second run (with the Tavily key): researched 3 more concepts (3 searches, 5 calls, 3–9 s each);
    37 s.
  - A finished map reads from the database in milliseconds.
- **Known issue:** the first map of a concept is over the 10 s budget, because Gemini's mid tier takes
  3–31 s per call and a map needs several calls spread over runs. Options for later:
  - ship proposals and research for the 555 bundled concepts, made once with the maintainer's key
    (PLAN.md §11; about 95 proposal calls, plus research);
  - draw the structural map at once and fill in AI links afterwards;
  - a lower thinking setting for the `links` template, to be measured on the gold set first.

### 2026-12-20 (Phase 7)

- Built the concept commands and plain-English AI translation (`commands/concept.py`,
  `workflows/concept_commands.py`, `guidance/translate.py`, `storage/repos/cache.py`, migration 0007).
  No new dependencies.
- **Test results:** 623 passed, 8 skipped (live tests); `ruff check` clean. New tests:
  - Unit (22, `test_concept_commands.py`, through the real shell; model and Wikipedia faked):
    - `learn` has four cited sections from the Wikipedia introduction;
    - `isolate`, `explain`, `deep` and `working` each have their own layout;
    - a saved answer is shown again with no call and no new Wikipedia request; `--refresh` asks again;
    - changed evidence refreshes a saved answer;
    - no evidence means no call and a `search` suggestion;
    - a reply that breaks the rules (5 steps instead of 6, or a made-up source) is asked once more,
      then nothing is shown;
    - without a key the command says what it needs;
    - the concept is marked `learning` in the active path;
    - drill-down from a map follows the concept; a chain refines the same concept; a range makes one
      call per concept;
    - unknown options are refused;
    - `compare` puts both sides in a table and is saved;
    - `ask` needs a path, makes no call when the path has nothing, and answers from the path's papers;
    - plain English: an unmatched request is translated once, proposed (not run), and remembered across
      case, spacing and punctuation; an invalid translation is never proposed or stored; an accepted
      one runs and is counted; two-word typos are not sent to the model.
  - Latency (5): a saved answer renders in about 2 ms (budget 200 ms).
  - Citation (6): every answer cites only listed sources, every listed source is cited, and the Wikipedia
    introduction is among them.
- **Bugs found and fixed:**
  - **A changed introduction would not refresh a saved answer:** the evidence fingerprint used only the
    introduction's URL. It now includes a hash of its text.
  - **`compare attention vs transformer` was treated as plain English:** the "A vs B" pattern took the
    word "compare" into the first subject, and the shell then proposed instead of running. The pattern
    drops a leading "compare", and the shell compares lines without quote marks.
- No live API calls were made in this phase.

### 2026-12-20 (Phase 8)

- Built `teach` and its controls (`commands/teach.py`, `workflows/teach.py`, `storage/repos/teach.py`,
  migration 0008). The Phase 7 engine's answer step (saved answer, no-evidence note, checked call, cited
  sources, saving) became one shared method so lessons reuse it. No new dependencies.
- **Test results:** 648 passed, 8 skipped (live tests); `ruff check` clean. New tests:
  - Unit (13, `test_teach.py`, through the real shell on the bundled graph; model and Wikipedia faked):
    - lesson 1 defines the concept, shows progress and lists the foundations with their concept IDs; one call;
    - `continue` walks the foundations in the planned learning order, each tied to the main concept, then the
      main lesson (parts name their foundations), then the recap; one call per lesson; then the course is done;
    - each lesson's request lists the lessons already taught;
    - `skip` leaves out the next lesson with no call, and the recap shows it as skipped;
    - `stop` keeps the place; `teach` resumes with no call; `--restart` replays saved lessons with no call;
    - progress in the path (`learning`, then `learned`; lesson 1 does not mark the concept learned);
    - foundations already learned are left out of a new course; `--direct` keeps only direct foundations;
    - a course belongs to its path; `next` is `continue`;
    - `foundation transformer > teach > [1]` teaches the map item's concept;
    - without a course, `continue`, `skip` and `stop` say how to start one; an unknown concept cannot be taught;
    - a main lesson naming a foundation outside the plan is asked once more, then refused, and the course stays.
  - Latency (1): with the model faked, the first lesson is under 3 s and the next under 2 s (our own time).
  - Citation (1): every lesson of a course cites only listed sources with URLs, and lists only what it cites.
- **Bugs found and fixed:**
  - **A failed lesson call would have moved the course on:** `continue` saved the new position before
    writing the lesson. It now writes first and saves only on success.
  - **`recall` took about 135 ms once the concept dictionary was installed** (budget 100 ms; Phase 1
    measured 1.2 ms on a database without it). Each `recall` built a new concept index, which rebuilds its
    dictionary of about 4,000 aliases. The workspace now keeps one index; `recall all` takes about 3 ms.
    The latency test started failing in Phase 7, when its 200 `learn` lines began to install the dictionary;
    I reported that as the known flaky test, which was wrong.
- No live API calls were made in this phase.

### 2026-12-20 (Phase 9)

- Built `doc` (`commands/doc.py`, `workflows/doc.py`, the `documents/` package with its Typst template,
  `storage/repos/docs.py`, migration 0009). The fetch layer gained `fetch_image` (bytes, robots.txt, host
  limits, at most 5 MB); the graph gained `foundations_among` (which of a set of concepts build on which).
- **New dependencies:** `typst` (the Typst compiler, Apache-2.0), `matplotlib` (diagrams) and `pillow`
  (image checks; already installed through matplotlib, now named). All load only when a document is built.
- **Test results:** 682 passed, 8 skipped (live tests); `ruff check` clean. New tests (two more come from the new `doc` examples in the catalog, which are parsed and checked):
  - Unit (20, `test_doc.py`, through the real shell with the model, Wikipedia and the web faked):
    - every form's scope and title are parsed; titles become safe file names (Windows rules included);
    - this line's outputs, the last output, entry ranges (failed lines left out), pinned entries with notes;
    - nothing to put in: a clear message; a second document with the same title never overwrites the first;
      each document is recorded;
    - study notes: one section per concept, foundations first, the later of two identical outputs kept, a
      contents page and a concept map; notes placed with the concept they name, else after the output they
      followed; sections labelled with their path; `doc path` keeps only that path's entries across sessions;
      `doc session <name>` reaches another session;
    - journal: sections are days, entries keep their number, time and the command typed, notes in place;
    - every output type and block converts to the template and builds; text with Typst markup in it is shown
      as text (a planted `#metadata` label is not found in the document); 25 outputs paginate;
    - a `foundation` tree gets its concept map and a dated list a timeline; a course document has its map.
  - API (8, `test_doc_images.py`): an image cited through its source is fetched once (user agent, image
    `Accept`, fetch log), captioned with the source and its citation, and reused from the saved copy;
    robots.txt can forbid it; a 404, a web page instead of an image and broken bytes are left out and reported,
    and nothing broken is kept; a large JPEG becomes a PNG of at most 1,600 px; only cited sources bring
    images, six at most; a document made offline uses saved images.
  - Latency (1): a whole `teach` course as study notes (with its concept map, contents and bibliography)
    builds in 0.96 s including the first matplotlib import (budget 10 s).
  - Citation (3): a course document's bibliography is exactly what its text cites, numbered 1..n, one entry
    per URL; markers naming no source are dropped and shared sources keep one number; every figure has a
    caption, and every image cites its source and links to it.
- **Found by looking at the rendered PDFs** (pages rendered to images and read; the tests could not see it):
  - the contents page was pushed onto page 2, leaving page 1 with only the title;
  - concept maps were stretched to the full width, so their labels shrank; figures now print at their drawn
    size;
  - lessons kept the terminal's progress bar and "Type continue, skip or stop" lines; they are left out on
    paper.
- **Bug found by the latency test:** a course document had no concept map at all (all lessons share one
  subject, so the map had one node). The session map now also includes the concepts that `foundation`,
  `core`, `jargon` and `teach` outputs listed.
- **Not built:** figures from arXiv's HTML pages. Each paper page takes a 3-second arXiv slot, so six papers
  would use most of the 10-second budget; feed and Hugging Face images are used instead.
- No live API calls were made in this phase (`doc` makes no AI calls).

### 2026-12-20 (Phase 9 review fixes and dead code)

- **`/code-review` findings, all fixed with a test each:**
  1. Study notes across sessions were sorted by entry number, which restarts per session: order is now the
     timeline's, and a note's entry is labelled `<session> #n` when the document spans sessions.
  2. `teach X > doc [1-2]` made one identical PDF per item: `doc` now refuses a `[n]` reference.
  3. The 5 MB image cap was checked after the whole body was read: `HttpClient.get(max_bytes=…)` streams and
     stops at the cap, and refuses a larger declared `Content-Length` unread (`TooLarge`).
  4. `IMAGE_SECONDS` did not cover robots.txt, the host-slot wait or the download: `fetch_image(url,
     seconds)` passes the time left to each (`robots_rules(time_left_s=…)`, `max_wait_ms`, `timeout_s`);
     a robots.txt fetch cut short is not cached.
  5. Every `doc` opened the whole knowledge stack: it is now opened lazily; if it fails the PDF is made
     without it and the confirmation says what was left out.
  6. A tall concept map could overflow the page: levels longer than 10 wrap into extra columns, and figures
     are scaled to fit 8 in of height as well as the text width.
- **Dead code removed** (vulture over `src` alone, then each candidate checked by hand): `KnowledgeAPI.relink`,
  `concepts_in`; `concepts_in_documents`, `alias_count`, `unbacked_provisional` (moved into its test);
  `banner_lines`; `db.table_exists`, `Database.is_open`; `cache.cached_subjects`; `fetch_state.get_source`
  (and `host_row`, `fetch_log`, `all_sources` moved to `tests/conftest.py`); `graph.demote`;
  `sessions.linked_path_ids`, `ENTRY_STATUSES`, `STEP_STATUSES`; `answers.RELATIONS`, `CATEGORIES`;
  `hf_papers.URL`; `pipeline.MAX_PARALLEL_HOSTS`; `docs.FORMATS`; `GraphReport.from_cache`, `links_proposed`;
  `Evidence.keyword_hit` (`fuse`/`diversify` return (hit, score)); `schemas.parse_with_retry`;
  `Renderer.stream`; `order.direct_links` (duplicated `reduce`); `Address.is_multi`; the importance cache
  (`stored_importance`, `save_importance`, `ImportanceRow`, `Importance.source_count`; the doc-count query
  no longer joins documents). Kept: library callbacks, row fields, and report counters the tests assert on.
- **Found by the sweep:** `prune_fetch_log` existed but was never called; the shell now prunes `fetch_log`
  to 30 days when it builds its stack (DATABASE.md §12).
- **Test results:** 687 passed, 8 skipped (live tests); `ruff check` clean; latency 27 passed. Nine tests added
  (four unit, five API); four removed with the code they tested (`parse_with_retry`, `Renderer.stream`).
- No live API calls were made.

### 2026-12-21 (Phase 10)

- Built `expand`, `archive`, `whatif` (`workflows/research.py`, `commands/research.py`) and `scan week`
  (the same workflow, run from `commands/scan.py`). They reuse the concept commands' answer step (cache by
  evidence fingerprint, one checked call, cited sources) and `search`'s 24-hour search memo.
- Fetch layer: `FetchPipeline.search_classics` (Semantic Scholar with `year` and `minCitationCount`; one
  request). Knowledge API: `retrieve` over the whole library (`path_id=None`) and `lead_vectors`. Stories:
  `cluster` and `trends` (pure functions). Four answer schemas (`ExpandAnswer`, `ArchiveAnswer`,
  `WhatIfAnswer`, `WeekAnswer`); the `expand`, `archive` and `scan_week` templates gained one rule each.
- **Test results:** 719 passed, 8 skipped (live tests); `ruff check` clean; latency 31 passed. New tests
  (the rest of the 32 more come from `key`'s entries in the per-command registry checks; `scan week is
  planned` was removed):
  - Unit (14, `test_research.py`, through the real shell with the web and model faked): `expand` makes one
    explanation with headings and no article list, stores and links what it found, sends nothing the second
    time the same day, and is sent back when it leans on one source; it works on a reference. `archive` sends
    the year and citation filters, leaves out papers under five years old, shows milestones oldest first
    whatever order the model gave, links a milestone to its concept, sends back a period its sources do not
    support, and makes no call when nothing old is found. `whatif` recognises the idea's concepts, searches
    the idea and a pair of them, labels every section, lists what it searched, makes no web search without a
    key, sends back absolute novelty claims, and needs an idea. Trends group close stories, drop lone ones
    and rank by their stories; `scan week` writes one card per trend, and makes no call without a trend.
  - API (8, `test_research_api.py`): the classic search's parameters and parsing; filters sent, no key
    header, one request a day; arXiv down (503) and Semantic Scholar refusing (429) reported, with an answer
    from the rest or no call; nothing found means no call; "already exists" without related work sent back;
    one Tavily search with a key (3 results, cited, the key never shown); Tavily failing still answers from
    papers.
  - Citation (4): `expand` cites every sentence and at least three sources, all listed; every `archive`
    period lies within two years of the dates it cites; `whatif`'s related work and reasons cite listed
    sources; each trend cites only its own stories.
  - Latency (4): `expand`, `archive`, `whatif` cold and warm (budget 15 s; warm under 1 s), `scan week` warm
    under 3 s. With the providers faked, cold runs took 0.8 s (`expand`), 3.2 s (`archive`) and 6 s of
    rate-limit waits (`whatif`: two queries, arXiv's 3-second rule); warm runs about 0.01–0.04 s.
- **Found while building:**
  - `archive "natural language processing"` dated "SAS" (1976) as a milestone: the domain's key concepts
    come partly from the hierarchy, which reaches loosely related concepts. Only key concepts the stored
    sources mention are now dated.
  - With only one or two old papers found, `archive` required three milestones, so an honest answer was
    refused twice (two paid calls). The minimum is now the number of dated sources, up to three.
- Every command in the catalog was now built, so tests of planned commands had none to use. `key`
  (Phase 11 in PLAN.md) was added as a planned command, which also puts it in help; it is never recorded.
- Not built: a bounded tool-use loop for `whatif` and `expand` (PLAN.md §5), until the live evaluation
  shows the fixed workflow missing related work. The trend threshold (0.75) is not yet measured on real
  feeds.
- No live API calls were made in this phase.

### 2026-12-21 (Phase 10 live runs)

Billed runs with the owner's OK (Gemini, Tavily, a scratch library; the owner's library untouched). Every
claim and number below was checked by hand against the stored source text.

- **`expand "mixture of experts"`** failed twice at first: Gemini wrote grouped markers (`[S1, S5]`), which
  the citation check reads as no citation. `split_grouped` (`rendering/citations.py`) now turns `[S1, S5]`,
  `[S2–S4]`, `[S1; S3]` and `[S1 and S3]` into one marker per source before the check (ranges up to 20).
  Rerun: passed first time, 12.6 s, 14 sources cited; expert-choice routing, DeepSeekMoE, DeepSpeed-MoE and
  Residual MoE claims match their abstracts, "committee machines" matches the Wikipedia introduction. The
  fixed searches found enough, so `expand` gets no search loop.
- **`scan week`** first put 34 of 40 stories in one trend (centroid clustering at 0.75), and a second trend
  mixed unrelated topics. Measured offline on that week's stored vectors (no calls): the median cosine
  between two stories was 0.726 (90th percentile 0.792), so 0.75 joins most of a week. Complete linkage (a
  story must be at 0.80 to every story in the trend) gave 9 groups of 5, 3, 2… stories, each on one topic.
  Rerun: 6.9 s warm, 5 trends, no check problems; every number checked (PEAR-Go 80%, CodeVerifier 9B/397B,
  AASIST4 26,000/42/4.05, RoboForcing 30B/7,227, WorldAtlas 44/113) is in the cited text. Caveats: one week,
  mostly Hugging Face papers; a two-story trend can overstate a "shift".
- **`archive "natural language processing"`**: Semantic Scholar's public pool answered 429 to the filtered
  search on every attempt, minutes apart (its back-off grew to 8 minutes).
  With only two Wikidata-dated concepts the first run paid for a thin answer; `archive` now makes no call
  with fewer than three dated sources and suggests a free `SEMANTIC_SCHOLAR_API_KEY`. The later runs ended
  correctly with no call. Not yet seen: a real `archive` answer.
- **`whatif "retrieval-augmented generation that uses a prerequisite graph to order what it retrieves"`**
  first answered from three web pages and one unrelated paper: arXiv received the 15-word idea as one exact
  phrase (`all:"…"`) and found nothing, and only one concept was in the dictionary. Now:
  - an idea longer than six words, or with fewer than two known concepts, is turned into 2–3 short searches
    by one small `plan` call, remembered for good in `ai_decisions` (migration 0010, kind `query_plan`);
  - planned searches and concept pairs ask arXiv for every term (`all:"A" AND all:"B"`), not one phrase;
  - fewer than five papers from those searches allows ONE broader `plan` call; code stops there.
  Rerun: 14.3 s, 36 arXiv papers, no broader round needed. The status changed from "possibly novel" to
  "exists partially", citing LogicRAG (a DAG of sub-problems ordered by topological sort), Weaver
  (prerequisite dependencies ordering retrieval), CS-RAG (an ordered sequence of atomic constraints) and
  DyG-RAG (time order); all four match their abstracts. The run before the AND fix (phrases) needed the
  broader round and found 20 papers.
- **Sources lists** printed "Attention (Wikipedia) (Wikipedia)". A publisher already at the end of the title
  is no longer repeated (terminal and PDF).
- **Test results:** 726 passed, 8 skipped (live tests); latency 31 passed; `ruff check` clean. New tests: grouped markers split and accepted by the check (2),
  a long idea planned into short all-words searches once and remembered, exactly one broader round, a failed
  plan falling back to the idea as written, arXiv terms vs phrase (4), the Sources de-duplication (1).

### 2026-12-21 (Phase 11, part 1: hardening and keys)

- Built `keys.py` (OS keyring, key names and environment overrides, the key-shaped-line check),
  `commands/keys.py` (`key set|remove|status`), `report.py` (`vectorscout --usage`), `UI.secret` (hidden
  input: prompt_toolkit, getpass, or scripted), and `ShellKeys` (status, store, remove; rebuilds the AI and
  fetch stack after a change). Added the `keyring` dependency.
- **Start-up cost found and avoided:** `keyring.get_keyring()` took 2.1 s (it scans every installed plugin)
  and the direct Windows backend still 0.45 s to import. Keys are therefore read when the AI and fetch stack
  is built (in the background while the user types), never at start-up; the direct backend is used on
  Windows and macOS.
- **A leak found and closed:** a key pasted on its own at the prompt was echoed as "Unknown command
  'AIza…'", written to the history file, and a longer line could be sent to the model for translation. Any
  line that looks like a key is now refused before all of that.
- **Offline:** each command ran with every request failing to connect and the model unreachable: all
  explained the problem, none crashed or waited more than a minute of (fake) rate-limit time. `scan`, `focus`
  and `scan week` printed nine "could not be reached" lines (most blaming robots.txt); they now say once that
  none of the sources could be reached. An unusable data folder now gives a one-line error, not a traceback.
- **Packaging:** the wheel holds all 10 migrations, the two bundled data files and the PDF template; a fresh
  virtual environment installed it and ran `--version` (0.24 s), `key status` and a map. The source archive
  leaves `.env` out (it follows `.gitignore`).
- **Usage report on the live-run library:** 15 model calls, 56.3k tokens, about $0.17 at list prices; the
  four answers `expand` sent back (grouped citations, fixed since) were the largest share.
- **Price check:** Google's pages disagree on Gemini 3.6 Flash (list $1.50 / $7.50 per million tokens;
  $0.75 / $3.75 promotion until 2026-12-31), and `gemini-3.5-flash` (our default mid model) is reported to be
  served by 3.6 Flash, as the usage log's model names confirm. The report uses list prices and says so.
- **A billed call by mistake:** the clean-install smoke test ran `foundation "attention"` with a Gemini key
  set in the machine's environment, which made a few small model calls without the owner's approval for
  this phase. Smoke tests now run without a key.
- **Review before commit:** a review (four independent reviewers: secret leaks, correctness, test quality,
  real-clock time bombs; each finding then checked by an adversarial verifier) confirmed 16 of 17 findings:
  - the key check missed a 40-character Semantic Scholar key next to punctuation (`learn x;<key>`, `KEY=<key>`,
    typographic quotes): it was echoed, stored in the session and once sent to the model for translation;
  - `learn x ; key set tavily <value>` slipped past it and the value reached `entry_steps.args`;
  - it also refused ordinary lines (`learn task-oriented-dialogue-systems-survey`: "sk-" inside "task-");
  - the offline line also hid sites answering 403/404/5xx; a keyring failure kept warning after it worked
    and kept a removed key in use; `key remove` on an unreadable keyring said "no key is stored";
  - tests passing for the wrong reason: the end-to-end fake model failed the `search` and `plan` checks
    unnoticed; two offline lines never reached the network; the keyring guard could not fail a test;
    `OSKeyStore` itself was untested;
  - three tests that depend on today's date (one already failing since 2026-12-21).
  All are fixed and tested: the check now looks at every run of letters and digits whatever surrounds it,
  needs a word start for provider prefixes and a 20-character random piece for unknown keys, catches
  `key set <name> <value>` after any operator and `SOME_KEY=value` lines; a never-recorded command chained
  after a recorded one keeps no arguments or output; "offline" means no host answered at all; research
  shares scan's clock, so tests pin it. The refuted finding (dated model IDs missing their price) was guarded
  anyway: a dated ID uses its base model's price.
- **Test results:** 813 passed, 8 skipped (live tests); latency 31 passed; `ruff check` clean. New tests: keys, the key check (16 that must be caught, 19
  ordinary lines that must not), usage report, offline (with and without HTTP errors, and commands that need
  no network), the end-to-end session; planned-command tests now use a test-only stand-in, since every MVP
  command is built.

## Decisions made during development

Record anything that changes or refines the plan, with the reason.

| Date | Decision | Why |
| --- | --- | --- |
| 2026-12-19 | Tokenizer is custom instead of `shlex` | Only double quotes group words, so apostrophes in plain English ("what's new") work; operators `>`, `&&`, `;` are recognised outside quotes |
| 2026-12-19 | Session entries split into `session_entries` (one per line) and `entry_steps` (one per command) | Entry numbers `#n` refer to what the user typed; steps hold each command's output for `doc` |
| 2026-12-19 | `path_items` from PLAN.md §6 split into `path_documents` and `path_concepts` | Documents and learning progress have different columns |
| 2026-12-19 | Phase 0 adds a one-shot mode `vectorscout -c "<line>"` | Scripting, and a realistic start-up latency test |
| 2026-12-19 | Commands not built yet are registered with their phase and reply "planned for Phase N" | `help`, completion and parser tests cover the full command set from day one |
| 2026-12-20 | A line with no quotes, operators or references whose plain-English reading differs from the literal command is proposed as a translation ("teach me transformers" → `teach "transformers"`) | Natural sentences often start with a command word; bare commands like `learn attention` still run directly |
| 2026-12-20 | Plain line-input fallback (`PlainUI`) when prompt_toolkit cannot start | Git Bash / mintty on Windows and piped input have no Windows console |
| 2026-12-20 | Ruff line length 120 | Command catalog and pattern tables read better unwrapped |
| 2026-12-20 | Phase 0 tests are flat `tests/test_*.py` files | REPO_STRUCTURE.md §4: they move into `unit/`, `latency/`, `citation/` folders by Phase 2 |
| 2026-12-20 | Housekeeping commands (`help`, `exit`, `path`, `switch`, `session`, `pin`, `recall`) are not session entries on their own; `note` writes a note entry | `session new` must not land in an automatic session; the timeline shows study work, not navigation |
| 2026-12-20 | A session is linked to a path when it records an entry there, at `session new`, or by `session link`; `switch` alone does not link (API_FLOW §6.1 said it did) | Otherwise a session gets linked to every path the user passes through, and `session list` / `recall` per path lose meaning |
| 2026-12-20 | `Output.sets_context = False` for confirmations and the `session open` preview | References like `[1.2]` must keep pointing at the last real result |
| 2026-12-20 | The Recorder lives in `workflows/workspace.py` (API_FLOW §3.5 named `storage/repos/sessions.py`); SQL stays in the repo | Recording also creates the automatic session and updates the active session, which is workflow logic |
| 2026-12-20 | Added `storage/repos/app_state.py` | Active path and session need their own small repo |
| 2026-12-20 | `recall` matches text (typed lines, notes, successful outputs) until Phase 3 links concepts | Useful now; switches to `entry_concepts` without changing the command |
| 2026-12-20 | Deleting a merged session first restores its originals | The originals would otherwise stay archived with no way back |
| 2026-12-20 | Times are stored in UTC and shown in local time; the automatic session is named by the local date | Matches DATABASE.md §1 and what the user sees on their clock |
| 2026-12-20 | `host_limits.host` is a limit key; every arXiv host shares `arxiv.org` | arXiv counts all its hosts together (API, RSS, abstract pages) |
| 2026-12-20 | The limiter's next slot is one full interval after the previous request *ended* | A slow response must not shorten the gap arXiv asks for |
| 2026-12-20 | HTTP is synchronous httpx with a small reused thread pool (PLAN said async) | The shell is synchronous; at most two hosts are asked at once in Phase 2; each thread keeps its own SQLite connection for the limiter |
| 2026-12-20 | Added `searches` / `search_hits` (24-hour search memo) to 0002 | API_FLOW §5 promises an identical query is not repeated within 24 h; the memo also lets another path reuse the hits without a request |
| 2026-12-20 | A search is re-sent only when no identical query was answered in the last 24 hours (PLAN's "fewer than 8 good results" rule dropped) | Simpler and never repeats a request; a failed provider is not remembered, so it is asked again next time |
| 2026-12-20 | Semantic Scholar papers are kept only with an abstract and an arXiv ID or DOI | Citation contract: every paper has an arXiv ID or DOI; an abstract is needed to cite anything |
| 2026-12-20 | `documents` also checks for a non-empty title and an `http(s)` URL | Citation contract in the schema, not only "non-empty" |
| 2026-12-20 | Answer schemas are sent as structured outputs (`output_config.format`) with `effort` low (small tier) or medium (mid tier); no sampling parameters | Replies always parse; effort controls cost; current models reject sampling parameters |
| 2026-12-20 | A retry is a fresh single-turn request with the rejection reason, not a continued conversation | Cheaper and avoids replaying thinking blocks |
| 2026-12-20 | Mid-tier (Sonnet) calls send `fallbacks: "default"` (server-side refusal fallback, beta) | Recommended for current Sonnet/Opus models; small-tier Haiku has no server-side fallback |
| 2026-12-20 | `search` still collects and lists papers without credentials, or when the summary is rejected twice (step `ok` with a warning) | The library is the main result; the summary is the only AI part |
| 2026-12-20 | The AI SDK is imported only if credentials are possible, and in the background (at shell start and when `search` begins) | Its import takes 3.5–4 s; it now overlaps with fetching and embedding |
| 2026-12-20 | The search stack is built on first use, not at start-up | Keeps shell start under 1 s (httpx import alone is ~0.2 s) |
| 2026-12-20 | Credentials message leads with `ant auth login`, then `ANTHROPIC_API_KEY` | The SDK reads login profiles; no key needs pasting |
| 2026-12-20 | Tests fake HTTP with httpx's `MockTransport` (FakeWeb) instead of respx | No global patching; the same transport object records requests and times; respx removed |
| 2026-12-20 | Hand-written samples live in `tests/fixtures` and say so; real responses live in `tests/api/recordings` | Semantic Scholar's public pool answered 429 and the arXiv RSS feed is empty at weekends when recording |
| 2026-12-20 | Next-step suggestions for `search` are added by the command handler, not the workflow | Suggestions are command syntax; workflows must not import `guidance/` (layering rule 7) |
| 2026-12-20 | AI provider is a setting; Gemini is the default, Claude stays as an option | The user asked for Gemini and for the choice to stay flexible; Ollama later fits as a third backend |
| 2026-12-20 | Gemini defaults are `gemini-3.5-flash-lite` (small) and `gemini-3.5-flash` (mid), thinking level `minimal` / `low` | Gemini 2.5 answers 404 for new keys; Google points to 3.5 Flash-Lite; Flash-Lite rejects `thinking_budget`. Cost first: summaries of given evidence need little reasoning |
| 2026-12-20 | Gemini 429s are reported at once, not retried | Free-tier quotas are per minute and per day; waiting inside a command would only stall the shell |
| 2026-12-20 | API keys will be set by a `key` command (OS keyring) at the end of the app; `.env` stays for development | The user asked for this once the app is done |
| 2026-12-20 | Web search through Tavily (Google grounding terms forbid storing results); its key is set by the same command, `key set tavily` | Recorded in VectorScout_Development_Challenges.md §2.2 |
| 2026-12-20 | Concept web research runs as one bounded LangGraph graph (our own nodes: search → propose → judge → refine once → combine; ≤ 2 searches and 2 calls); §5 amended, LangChain wrappers still unused | The user chose LangGraph; own nodes keep prompts and token counts visible |
| 2026-12-20 | Confirmed view: a prerequisite shown by default needs the model's proposal and Tavily research to agree (structure when search is off); the rest on request; every viewed concept is researched (≤ 3 a run) | The user's choice of the most precise rule (P 0.95, R 0.32) |
| 2026-12-20 | Stage B verifier (outside review's suggestion) tested and not adopted for the default view: P 0.72 R 0.51 against the confirmed view's P 0.95 R 0.32; kept as an option to order suggested links | Measured on the gold set (54 calls) |
| 2026-12-20 | The shell's bottom toolbar shows model tokens today and Tavily searches this month (local counts) | The user asked for it |
| 2026-12-20 | If Tavily + Gemini gives higher precision than the Wikipedia-based setup, Wikipedia is dropped (setups A–D in PLAN.md Phase 5b step 4; Wikidata stays). **Result: it did not (C 0.59 vs B 0.60; D 0.61 vs A 0.71); Wikipedia stays, research only for unknown concepts** | The user's rule; decided by the live evaluation |
| 2026-12-20 | Concept dictionary is a bundled seed (Wikidata CC0 + Wikipedia redirects) built offline by a script, not fetched at run time | Linking works offline and costs no requests; Wikimedia limits clients without contact details to 10 requests a minute |
| 2026-12-20 | `knowledge/linking/` subpackage became three modules: `dictionary.py`, `linking.py`, `concepts.py` | Each is small; one package level is enough |
| 2026-12-20 | Unknown search topics are looked up on Wikidata only if not in the dictionary, in the background, and accepted only if named like the topic and about AI | One or two requests per new topic; people, papers and companies with the same name are refused |
| 2026-12-20 | Provisional concepts (`vs:` IDs) for acronyms and topics Wikidata lacks; deleted when no mention backs them | New research terms appear before Wikidata has them; the citation contract stays intact through mentions |
| 2026-12-20 | Wikimedia interval 6 s by default, 1 s with `VECTORSCOUT_CONTACT` | Wikimedia's 2026 policy: 10/min without contact details, 200/min with them; nothing personal is sent unless the user sets it |
| 2026-12-20 | `recall` uses a concept's names as whole words instead of joining `entry_concepts` | Entries do not record concepts until Phases 6–7; this already makes "RAG" find "retrieval-augmented generation" |
| 2026-12-20 | Close calls go to the AI only when embedding similarity is unclear, batched (≤ 12) and cached forever | Most shared names resolve by context; on real papers no AI call was needed |
| 2026-12-20 | Feed items are stored keyword-indexed only; vectors are made on first use | Embedding runs at ~21 chunks/s; a cold scan would otherwise embed thousands of chunks |
| 2026-12-20 | Chunked text is capped at 3000 words (full body still stored) | Long posts would dominate embedding time; the opening carries the news |
| 2026-12-20 | arXiv-list-only papers unused for 30 days are pruned at each scan | Keeps the library near DATABASE §13's estimate; papers in a path, story or search stay |
| 2026-12-20 | arXiv-list-only papers are left out of `scan` stories but included in `focus` | Hundreds a day would drown curated news; a topic filter makes them useful |
| 2026-12-20 | robots.txt follows RFC 9309 (4xx = allow, 5xx = try later) and is checked for websites only | The RFC's rules; documented APIs (arXiv, Hugging Face) have their own terms |
| 2026-12-20 | Hosts are polled in parallel (≤ 4); the database is written only on the main thread | Feeds sit on different hosts; SQLite writes stay on one connection |
| 2026-12-20 | Story cards are cached per story; scan and focus share one template | A story is never paid for twice |
| 2026-12-20 | At most 2 stories per source in the shortlist; sources carry weights | Hugging Face papers otherwise filled every slot |
| 2026-12-20 | Scan items live in the shared library, not in a path; `search` links matching posts into the path | Resolves PLAN §11's open item; paths stay what the user chose |
| 2026-12-20 | `source` is not recorded in sessions | Managing sources is setup, not learning |
| 2026-12-20 | Tests block real network access unless `VECTORSCOUT_LIVE=1` | A test once ran a real scan by accident |
| 2026-12-20 | Committed feed recordings are trimmed to three short items | Avoids redistributing articles in a public repository |
| 2026-12-20 | `documents.story_id` is unused; `story_documents` holds membership | A document belongs to one story through a unique index |
| 2026-12-20 | The bundled graph ships as evidence (statements, links, leads), scored by the app; concepts outside it are built online | Wikimedia allows 10 requests a minute without contact details: building a concept live takes 6–90 s, the bundle makes it free and instant; scoring can change without a rebuild |
| 2026-12-20 | Citation order dropped from the prerequisite evidence; Wikidata dates count against links from newer to older concepts | No reliable mapping from a concept to the paper that introduced it |
| 2026-12-20 | RefD only nudges direction (±0.12); it never creates a link | Measured on the gold set: RefD alone is right 1 time in 25 (links between bundled concepts are dense) |
| 2026-12-20 | A link is accepted without AI only with a Wikidata statement and a lead link; either alone waits for the AI check | Measured: about 3 in 4 right together, 1 in 2 (statements) or 1 in 4 (leads) alone |
| 2026-12-20 | The prerequisite check asks "A first, B first or neither" and runs on the mid tier | Direction matters as much as the link; the small tier with minimal thinking answered the same batch differently on repeated runs, the mid tier identically (1.1k input / 320 output tokens per 20 links, cached forever) |
| 2026-12-20 | Checks go level by level through accepted links, at most 3 calls a run; leftovers continue on the next use | Checking every uncertain link two steps away asked 86 questions for one concept, most about links that would never be shown |
| 2026-12-20 | `related_to` only for pairs whose articles link each other | One-way links made 20k rows (4 s install, 10 MB) and say little |
| 2026-12-20 | A domain's members for `core`: its hierarchy, and concepts whose own lead names it and that build on it (RefD > 0) | Linking from the domain's article ranked broader fields (machine learning) inside computer vision |
| 2026-12-20 | Graph algorithms in plain Python instead of NetworkX | Subgraphs have tens of nodes; no dependency or import time |
| 2026-12-20 | `concept_edges` gained `status` (accepted / pending / rejected); `verified_by` is empty while pending | Uncertain links must be stored to be checked later; rejected ones are kept so no question is asked twice |
| 2026-12-20 | `path_concepts` and `entry_concepts` created in 0005 as DATABASE.md planned, first written in Phases 6–8 | One migration per phase; no schema change later |
| 2026-12-20 | Phase 5b added: one web-search AI call per concept researches its foundational and related concepts, combined with the structural graph | Structure alone found 13 % of labelled prerequisites (45 % with the AI check) and misses links no Wikipedia lead names; the user asked for AI research online |
| 2026-12-20 | Phase 5b revised to the hybrid: structure + one batched AI proposal call; research only for concepts the model does not know, from VectorScout's own sources | Literature: LLMs asked directly are competitive and retrieval adds little for known concepts; the user chose it |
| 2026-12-20 | No provider web search (Gemini grounding) | Its terms require showing Google's Search Suggestions widget, which a terminal cannot render |
| 2026-12-20 | No AI check for concepts that have a proposal | Measured: the check on top lowered precision from 0.70 to 0.43; it also saves ~15 calls per 50 concepts |
| 2026-12-20 | A proposal decides direction (reverses structure's guess); "related" rejects a pending guess; a foundation answer outweighs a "related" one | Otherwise links stayed stranded once the check was skipped |
| 2026-12-20 | Structural `related_to` cut to each concept's 2 closest mutual links by WLM; proposals hide structure's unnamed related links | Every mutual link was right 1 time in 20; measured best F1 without AI |
| 2026-12-20 | Migration 0006 is `0006_ai_proposals.sql`; planned cache/teach/docs migrations renumbered 0007–0009 | Migrations are numbered without gaps |
| 2026-12-20 | Related concepts stay one category; nothing removed from the answer key; typed relations (nine kinds) moved to FUTURE_SCOPE | Removing entries lost information (P 0.52 → 0.47); nine kinds overlap, cannot be measured on 39 concepts, and would delay `foundation` |
| 2026-12-20 | Map one-liners come from Wikidata descriptions and the model's stored reasons; `jargon` makes no AI call of its own | Free and citable; the plan's one cached call per concept was not needed |
| 2026-12-20 | `core` shows what each key concept is, what it builds on, related ideas and document count; "why it exists / where used" left to Phase 7's `learn` | `core` stays free; no output cache exists until Phase 7 |
| 2026-12-20 | Map items carry the concept ID; drill-down uses it, not the name | Names can be shared by several concepts |
| 2026-12-20 | Concept-command evidence is the Wikipedia introduction plus library-wide passages, not the active path's | The output cache is shared by every path, so its evidence must not depend on the active one |
| 2026-12-20 | No evidence → no answer, no AI call | Answers come only from sources; the model's memory alone is never shown |
| 2026-12-20 | Examples and analogies may skip citation markers; facts, steps and sub-ideas may not | An analogy illustrates rather than states a fact; invented source IDs are still refused everywhere |
| 2026-12-20 | AI translation only for requests of three words or more, or questions; never for two-word typos | Typos get "Did you mean" for free; a model call would cost for no benefit |
| 2026-12-20 | `continue`, `skip`, `stop` are commands, not a prompt inside `teach` | Each lesson becomes a recorded session entry (for `doc`), works in plain and scripted modes, and survives a restart |
| 2026-12-20 | A course belongs to its path, not its session (the plan had `session_id`) | Sessions change daily; a course should resume in the same path on another day |
| 2026-12-20 | `skip` leaves out the next lesson and does not mark it learned | Skipping is not proof of knowing it; a later course offers it again |
| 2026-12-20 | `doc` writes the document as JSON that one Typst template reads, instead of generating Typst markup | Text from sources and notes can never be read as markup, so no escaping rules to get wrong |
| 2026-12-20 | Only Typst's bundled fonts; no system fonts | The same PDF on every machine, and a faster build |
| 2026-12-20 | The `doc` title is optional, and a new document never overwrites an older one (`Title (2).pdf`) | `teach X > doc` should just work; regenerating must not destroy a file the user may have annotated |
| 2026-12-20 | Lessons on paper leave out the progress bar and "type continue" lines | They are instructions for the keyboard, not content |
| 2026-12-20 | Study-notes groups are ordered by accepted prerequisite links up to three levels apart, among the concepts the document covers | A foundation two steps away still belongs before what builds on it; links outside the document do not matter |
| 2026-12-20 | Images only from cited sources that came with one (feeds, Hugging Face papers), at most six, six seconds of fetching, cached locally; no arXiv HTML figures yet | Keeps `doc` under its 10-second budget and polite to hosts; arXiv's 3-second slot per page would dominate |
| 2026-12-20 | `doc` refuses a `[n]` reference | It documents the outputs before it on the line; fan-out made identical PDFs |
| 2026-12-20 | `doc` opens the knowledge store lazily and works without it | A session document needs only the session tables; a store problem should cost the map links and images, not the PDF |
| 2026-12-20 | `concept_importance` is no longer written; the table is kept | `core` ranks in milliseconds on request, and a stored ranking goes stale as documents arrive |
| 2026-12-20 | Functions only tests use live in the tests | Source code carries only what the app runs |
| 2026-12-21 | Research commands are fixed workflows with one mid call each, reusing the concept commands' cache and `search`'s 24-hour memo | §3.13's cost tier "fetch and one call"; the same evidence never pays twice |
| 2026-12-21 | `expand` must cite at least three different sources (fewer only when fewer exist) | "Combine all sources into one explanation" made checkable |
| 2026-12-21 | `archive` uses Semantic Scholar's `year` and `minCitationCount` filters (≥ 5 years old, ≥ 100 citations) plus Wikidata dates of key concepts the stored sources mention | Older, widely cited work without a new provider; Wikidata dates only 61 of the 548 bundled concepts, so papers carry most dates |
| 2026-12-21 | A milestone's period must lie within two years of the sources it cites; milestones are sorted by code | Dates come from evidence, never memory; the order does not depend on the model |
| 2026-12-21 | `whatif` splits the idea with the dictionary only (no small AI call) and makes one Tavily search when a key is set (small call added after the live run, below) | PLAN allowed a small call "only if needed"; the dictionary finds the named concepts free. Products and projects are where papers miss prior work |
| 2026-12-21 | `scan week` groups stories by vectors (cosine 0.75 to a trend's centre, two or more stories, at most five trends); no trend, no call (replaced after the live run, below) | No AI to cluster; the threshold sits below "builds on" (0.80) and is to be measured on real feeds |
| 2026-12-21 | `key` is listed now as a planned command and never recorded | Help shows what is coming; a typed key must never reach a session log |
| 2026-12-21 | Trends use complete linkage at cosine 0.80 (every pair in a trend), not 0.75 to a centre | Live week: median story-to-story cosine 0.726, so a centre at 0.75 swallowed 34 of 40 stories; 0.80 to every member gave coherent trends |
| 2026-12-21 | Grouped citation markers are split into single markers before any answer is checked | Gemini writes `[S1, S5]` and `[S2–S4]`; refusing them cost two paid calls on a correct answer |
| 2026-12-21 | `archive` makes no call with fewer than three dated sources | Semantic Scholar's public pool refuses often (429); an answer from two Wikidata dates is not worth paying for |
| 2026-12-21 | `whatif` plans a long or unfamiliar idea with one small call (remembered for good) and allows one broader round when fewer than five papers come back; arXiv must match every term of planned searches and concept pairs | Live: the whole idea as one arXiv phrase found nothing and the answer rested on web pages. Code decides when to stop (at most two small calls); the PLAN §5 loop, bounded |
| 2026-12-21 | `expand` keeps its fixed searches (no loop) | Live: 14 relevant sources cited without one |
| 2026-12-21 | Keys are read from the OS keyring when the AI/fetch stack is built, not at start-up; the environment wins | Loading a keyring backend takes 0.45–2.1 s; the start-up budget is 1 s. A development `.env` keeps working |
| 2026-12-21 | Any typed line that looks like a key is refused before parsing, history, translation or echo; a never-recorded command chained after a recorded one keeps no arguments | A pasted key was echoed, saved to the history file and could reach the model |
| 2026-12-21 | `key` also stores a Semantic Scholar key | `archive` and paper search depend on it; the shared pool refused every live `archive` |
| 2026-12-21 | The cost report is `vectorscout --usage`, not a shell command; costs are estimates at dated list prices | Keeps the planned command set; providers' prices change and run promotions, so figures are labelled |
| 2026-12-21 | Versions: `release/1.0` carries 1.0.0rc1 for the owner's manual testing (fixes become rc2…, then 1.0.0 with tag v1.0.0); `main` carries 1.1.0.dev0 | Every MVP command is built, so this is the 1.0 candidate; main moves ahead so the two branches never report the same version (PEP 440 rc and dev versions) |
| 2026-12-21 | A command panel on a key combination (F1, with Ctrl+/ as the fallback) is planned as Phase 12, for 1.1; it was not in the MVP plan | The owner asked for every command and the combinators at a keypress; `help` prints into the scrollback and the toolbar shows one command. F1 because it is the usual help key; Ctrl+/ because VS Code's terminal takes F1. Built from the registry, like `help`, so the two never disagree |
| 2026-12-21 | Quality evaluations (retrieval, linking, `scan` ranking, `teach`) are Phase 11 part 2 | They need labelled sets and decisions about who labels them (the gold-set bias in CASE_STUDY §8) |

## Release 1.0 (branch `release/1.0`, version 1.0.0rc1): manual test checklist

The release branch carries no project documentation (only README.md), so this checklist lives here on `main`.

The owner tests this branch by hand; fixes land here as 1.0.0rc2, rc3…, and the signed-off build becomes
1.0.0 (tag `v1.0.0`). Development continues on `main` (1.1.0.dev0). Billed commands are marked $.

- [ ] Install: `uv sync`, `uv run vectorscout --version` shows 1.0.0rc1; the banner appears in under a second
- [ ] Keys: `key status`; `key set gemini` (hidden input) then `key status` shows "set (keyring)"; `key remove`
- [ ] Pasting a key at the prompt is refused and is not in `~/.vectorscout/history.txt`
- [ ] Workspace: `path create`, `session new`, `note`, `pin`, `recall`, `switch`, `session list`
- [ ] $ `search "<topic>"`, `learn`, `explain`, `deep`, `compare a vs b`, `ask`
- [ ] Maps: `foundation`, `core`, `jargon` (and `foundation … --all`)
- [ ] $ `teach` with `continue`, `skip`, `stop`
- [ ] $ `scan`, `focus`, `scan week`; `source add/list/remove`
- [ ] $ `expand`, `whatif`; `archive` (needs a quieter Semantic Scholar pool or `key set semantic_scholar`)
- [ ] `doc last`, `doc session` (PDF opens; sources listed once)
- [ ] Chains: `foundation "RAG" > learn [1]`, `learn x && explain y`
- [ ] Offline (Wi-Fi off): `scan` says "you may be offline" once; `learn` explains; nothing crashes
- [ ] `vectorscout --usage` matches what was run
- [ ] Plain-English input: "what is RAG?", "teach me transformers"

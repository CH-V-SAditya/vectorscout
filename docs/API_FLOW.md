# VectorScout — API Flow

How a typed line becomes output: the layers it passes through, the internal
interfaces between them, the AI-call contract, every external API, and the
exact flow of every command and combinator.

Related documents: `PLAN.md` (what and why), `docs/REPO_STRUCTURE.md` (where
code lives), `docs/DATABASE.md` (tables named here), `PROGRESS.md` (status).

## 1. Layers

```text
┌──────────────────────────────────────────────────────────────────────┐
│ shell/      prompt, completion, hints, banner, confirmations         │
├──────────────────────────────────────────────────────────────────────┤
│ guidance/   plain English → command (patterns, then AI in P7)        │
│ syntax.py   tokens → Line(groups → steps), references                │
│ commands/   registry + binding, executor, handlers (cmd_*)           │
├──────────────────────────────────────────────────────────────────────┤
│ workflows/  multi-step logic per command (search, scan, teach, ...)  │
├───────────────────────┬──────────────────────┬───────────────────────┤
│ knowledge/ (KnowledgeAPI) │ ai/ (AIClient)    │ fetch/ (FetchPipeline)│
│ retrieval, linking,   │ prompts, schemas,    │ scheduler, limiter,   │
│ graph, progress       │ model API calls      │ adapters, robots      │
├───────────────────────┴──────────────────────┴───────────────────────┤
│ storage/    SQLite repositories (the only SQL)                       │
├──────────────────────────────────────────────────────────────────────┤
│ rendering/  Output → rich or plain terminal text; citations check    │
└──────────────────────────────────────────────────────────────────────┘
```

Rules (from `docs/REPO_STRUCTURE.md` §3): only `storage/` runs SQL; only
`fetch/` calls source APIs; only `ai/client.py` calls the model API;
handlers call workflows; every result is an `Output`.

## 2. The life of a line

Every line goes through the same eleven stages.

| # | Stage | Module | What happens | Can stop the line? |
| --- | --- | --- | --- | --- |
| 1 | **Read** | `shell/app.py` | prompt_toolkit reads the line; completion and hints help while typing. Planned (Phase 12, PLAN.md §3.14): F1 or Ctrl+/ opens the command panel over the prompt; Enter puts a command's syntax into the line, Esc returns to it unchanged; nothing reaches stage 2 | Ctrl+C clears, Ctrl+D exits |
| 2 | **Classify** | `shell/app.py` | Empty → ignore. First word is a command → stage 3. Otherwise: one or two words → "Unknown command, did you mean …"; longer text or a question → stage 2a | Yes |
| 2a | **Plain English** | `guidance/patterns.py`, later `guidance/translate.py` | Free pattern match; else (P7) cached translation; else one small-model call. The proposed command is shown, editable, and runs only on Enter | Yes (cancel) |
| 3 | **Parse** | `syntax.py` | Tokens → `Line(groups, connectors)`; references bound to steps (`deep > [2]`) | ParseError → message, nothing runs |
| 4 | **Validate** | `commands/registry.py` | Each step: command exists, arguments bind to its `ArgKind` | **Failsafe** (§2.1) |
| 5 | **Record start** | `workflows/workspace.py` (P1) | If the line holds a recorded command: new `session_entries` row (typed text, line text, active path); creates the date-named session if none is active | No |
| 6 | **Execute groups** | `commands/executor.py` | Groups run left to right; `&&` runs the next group only if the previous succeeded; `;` always runs it | Per group |
| 7 | **Execute steps** | `commands/executor.py` | Within a group, `>` steps run in order. Each step: resolve its subject (§2.2), cost guard for fan-out (§2.3), call the handler | `Invalid reference` stops the whole line |
| 8 | **Handler → workflow** | `commands/*.py` → `workflows/*.py` | The handler binds arguments and calls one workflow, which uses KnowledgeAPI, FetchPipeline and AIClient | Errors → step failed |
| 9 | **Check citations** | `rendering/citations.py` | Markers must point to listed sources; broken output is withheld | Step becomes `withheld` |
| 10 | **Render** | `rendering/render.py` | Rich or plain; Sources footer; next-step suggestions (validated) | No |
| 11 | **Record end** | `storage`, `telemetry.py` | `entry_steps` row per step (output JSON, tokens, latency); `usage_log` row; `sessions.last_output_json` updated | No |

### 2.1 Failsafe

Before anything runs, every step is validated. If any step is invalid:

- if the **first** step is valid, only it runs, and the problem is reported:
  `Only the first command ran: <problem>`;
- otherwise nothing runs and the problem is reported.

### 2.2 How a step finds its subject

In order of precedence:

1. **Explicit reference** (`learn > [2]`, `explain [*]`): resolved against
   the *previous output*: the output of the step before it in the same
   group, or the session's last output for the first step. Unknown
   reference → `Invalid reference`, the line stops.
2. **Arguments** (`learn "RAG"`).
3. **Implicit subject** for a `>` step with neither (`isolate "x" > explain`):
   the previous output's `subject`.
4. Otherwise, if the command needs a subject: validation error.

### 2.3 Fan-out and the cost guard

A multi-item reference (`[*]`, `[1-3]`) runs the handler once per item and
merges the results with `rendering.model.combine()` (sources renumbered).
If the command is not free and there are more than **5** items, the user is
asked first, with the number of calls. (Saying how many are already saved in
`output_cache`, and so free, is planned but not built yet.)

### 2.4 Data passed between steps

`>` passes the whole previous `Output` (its numbered items, subject,
sources) to the next step's `CommandContext.previous`. `&&` and `;` pass
nothing except success or failure; each group starts from the session's last
output. `doc` at the end of a line receives every `Output` produced earlier
on that line (`CommandContext.line_outputs`).

## 3. Internal interfaces

Signatures are the contract between layers. Names match the code.

### 3.1 Shell and commands

```python
# commands/context.py
@dataclass
class ShellState:
    last_output: Output | None        # target of references for the next line
    path: PathRef | None              # P1
    session: SessionRef | None        # P1

@dataclass
class CommandContext:
    step: Step                        # parsed step (syntax.py)
    args: BoundArgs                   # arguments bound by the CommandSpec
    item: Item | None                 # the referenced item for this run (fan-out runs once per item)
    subject: str | None               # resolved subject text (§2.2)
    previous: Output | None           # output of the step before (or session's last output)
    line_outputs: list[Output]        # outputs produced earlier on this line (for doc)
    state: ShellState
    services: Services                # knowledge, fetch, ai, recorder (filled per phase)

# commands/registry.py
class Cost(StrEnum): FREE, SMALL, MID, FETCH, LESSON
class ArgKind(StrEnum): NONE, TEXT, OPTIONAL_TEXT, COMPARE, SUBCOMMAND, RAW

@dataclass
class CommandSpec:
    name: str; group: str; summary: str; syntax: str; accepts: str
    cost: Cost; phase: int; arg: ArgKind
    examples: list[tuple[str, str]]          # (line, what happens)
    subcommands: dict[str, str] = {}         # name → syntax
    aliases: tuple[str, ...] = ()
    handler: Callable[[CommandContext], Output | None] | None = None   # None = not built yet
    def bind(self, step: Step, chained: bool) -> BoundArgs   # raises BindError

# commands/executor.py
class Executor:
    def run_line(self, line: Line, typed_text: str) -> LineResult
```

### 3.2 KnowledgeAPI (`knowledge/api.py`, grows from P2)

The single entry point workflows use for stored knowledge.

```python
class KnowledgeAPI:
    # documents (P2, built)
    def store_documents(self, docs: Sequence[SourceDocument], path_id: int | None, added_by: str,
                        source_id: int | None = None) -> StoreResult      # ids, created, linked, keyword_only
    def link_documents(self, path_id: int, ids: Sequence[int], added_by: str) -> int
    def retrieve(self, query: str, path_id: int, k: int = 10) -> list[Evidence]   # hybrid search
    def documents(self, ids: Sequence[int]) -> dict[int, DocumentRow]
    def document_count(self, path_id: int) -> int
    def recent_search(self, provider: str, query: str, max_age_s: int = 86_400) -> list[int] | None
    def remember_search(self, provider: str, query: str, ids: Sequence[int]) -> None
    def warm_up(self) -> None                                                    # loads the model in background
    def documents_for(self, path_id: int, since: str | None = None) -> list[DocumentRef]   # P4 (scan)
    # concepts (P3)
    def link_text(self, chunk_ids: list[int]) -> list[Mention]
    def resolve_concept(self, text: str, context: str | None = None) -> ConceptRef | Ambiguous | None
    # graph (P5): KnowledgeAPI.graph is a ConceptGraph (knowledge/graph/store.py)
    graph.ensure() -> int                                    # installs the bundled graph once (no network, no AI)
    graph.prerequisites(concept_id, depth=2, with_evidence=False) -> PrereqGraph   # accepted links, in order
    graph.learning_order(graph: PrereqGraph) -> list[ConceptRow]
    graph.relations(concept_id) -> dict[str, list[str]]      # prerequisites / parts / related (for jargon, P6)
    graph.core_concepts(domain_id, n=6) -> list[Importance]  # computed without AI, stored
    graph.needs_build(concept_id) -> bool                    # outside the bundle and never built
    graph.add_live_evidence(concept_id, entity, link_titles, intro) -> int
    graph.pending_pairs(concept_id, depth=2) -> list[PendingPair]
    graph.apply_check(pair, first: str | None, model) -> None
    # AI-proposed links (P5b)
    graph.cached_proposal(concept_id, template, version) -> Proposal | None
    graph.resolve_name(name, exclude) -> str | None          # article title, dictionary; "(qualifier)" dropped
    graph.apply_proposal(proposal, source, kind="ai_proposal") -> ProposalResult   # combine with structure
    graph.remember_proposal(proposal, template, version, model) -> None
    # progress and sessions (P1, P5)
    def mark_progress(self, path_id: int, concept_id: str, status: str) -> None
    def recall(self, concept_id: str, path_id: int | None) -> list[EntryRef]
```

`Evidence` = chunk text + document metadata (`DocumentRow`) + fused score +
whether it matched a keyword. Citation IDs (`S1`, `S2`…) are assigned per
prompt by `ai/prompts.number_evidence`, one per document.

### 3.3 FetchPipeline (`fetch/pipeline.py`, P2/P4)

```python
class FetchPipeline:
    # built in P2
    def search_papers(self, query: str, *, limit: int = 25,
                      providers: tuple[str, ...] = ("arxiv", "semantic_scholar")) -> list[ProviderResult]
    def poll_due(self, *, now: datetime | None = None, only: set[str] | None = None) -> PollReport
    # P3
    def lookup_concept(self, name: str) -> list[WikidataItem]
    def wikipedia_redirects(self, title: str, max_wait_ms: int = 1500) -> list[str]
    # P5
    def concept_graph_data(self, qid: str, title: str | None) -> tuple[dict | None, list[str], str]
    def wikipedia_intro(self, title: str) -> str               # P5b: the lead, for an unknown concept
    def search_web(self, query: str, max_results: int = 5, *,  # P5b: one Tavily basic search (1 credit);
                   exclude_wikipedia: bool = True) -> list[WebResult]  # logged in usage_log as tavily-basic
        # (Wikidata statements, titles the Wikipedia article links to, its lead): two requests
    # P4
    def discover(self, text: str) -> Discovery              # source add: URL, feed URL or preset name
    def follow(self, found: Discovery) -> int
    def unfollow(self, source_id: int) -> None
    def sources(self) -> list[Row]
    def robots_rules(self, url: str) -> robots.Rules         # cached a day per host
    # later
    def fetch_full_text(self, document_id: int) -> str      # on demand (P7)
```

Every request goes through `fetch/http.HttpClient.get`: robots check (blogs
and other websites, P4) → `host_limits` slot (`fetch/limiter.py`) →
conditional GET → fetch log. Adapters turn the body into `SourceDocument`s; deduplication
against the database happens when the Knowledge API stores them.

- `search_papers` asks each provider once, in parallel on a small reused
  thread pool (different hosts, separate limits). A provider that is down,
  rate-limited or in backoff becomes `ProviderResult.problem` instead of an
  exception, so the other provider's results still count.
- `poll_due` polls every due source (arXiv lists, Hugging Face Daily
  Papers, RSS, Atom, WordPress) with `If-None-Match` / `If-Modified-Since`.
  Different hosts are fetched in parallel (at most 4), each host's sources
  one after another. Worker threads only fetch and parse; robots rules,
  poll results and documents are written on the caller's thread.
- Websites (`rss`, `atom`, `wordpress`) are checked against `robots.txt`
  (RFC 9309: 4xx = no rules; 5xx or no answer = try later). Documented APIs
  are used under their own terms and not checked.
- HTTP is synchronous `httpx` with threads, not async: the shell is
  synchronous.

### 3.4 AIClient (`ai/client.py`, P2)

```python
class AIClient:
    def ask(self, template: StyleTemplate, schema: type[T], evidence: Sequence[Evidence], task: str,
            *, check: Callable[[T], list[str]] | None = None, retries: int = 1) -> AIResult[T]   # P2
    def warm_up(self) -> None              # import the SDK in the background (Claude 3–4 s, Gemini ~0.8 s)
    def ask_batch(self, template, schema, tasks: list[BatchTask]) -> list[AIResult]   # offline jobs (P5)
    def classify(self, kind: str, question: str, options: list[str]) -> Decision     # close calls (P3)

@dataclass
class AIResult[T]:
    answer: T; sources: list[NumberedEvidence]; model: str
    input_tokens: int; output_tokens: int; cache_read_tokens: int; latency_ms: int; attempts: int
```

`AIClient` is provider-neutral: it builds the system text, the user text and
the answer's JSON schema, and hands them to the backend chosen by
`VECTORSCOUT_AI_PROVIDER` (`ai/providers/gemini.py`, the default, or
`ai/providers/claude.py`). The backend returns a `Reply` (text, stop =
`end` | `max_tokens` | `refusal`, model, input / output / cache-read tokens);
retry, checks and the usage log are the same for every provider.

Model per tier (overridable with `VECTORSCOUT_MODEL_SMALL` / `..._MID`):

| Provider | Small | Mid |
| --- | --- | --- |
| `gemini` (default) | `gemini-3.5-flash-lite` | `gemini-3.5-flash` |
| `claude` | `claude-haiku-5-5` | `claude-sonnet-5-5` |

What one `ask` sends to **Gemini** (`client.models.generate_content`):

| Field | Value |
| --- | --- |
| `model` | the tier's model |
| `contents` | task + numbered evidence (+ the rejection reason on a retry) |
| `config.system_instruction` | rules + style template (identical across calls, so implicit prefix caching can apply) |
| `config.response_mime_type` / `response_json_schema` | `application/json` / the answer schema |
| `config.max_output_tokens` | 4,000 (small) / 12,000 (mid), thinking included |
| `config.thinking_config` | Gemini 3+: level `minimal` on small (Flash models), `low` otherwise; Gemini 2.5 (only for keys that still have it): budget 0 / 1,024 |

Usage mapping: input = `prompt_token_count − cached_content_token_count`;
output = `candidates_token_count + thoughts_token_count`; cache reads =
`cached_content_token_count`. Finish reasons `SAFETY`, `PROHIBITED_CONTENT`,
`BLOCKLIST`, `SPII`, `RECITATION` (or a blocked prompt) are declines (no
retry); `MAX_TOKENS` is retried once with "write a shorter answer". Errors:
bad key (400 "API key not valid", 401, 403) → `AIUnavailable`; 429 → "rate-
limiting this key" (no automatic retry, free-tier quotas are per minute and
per day); 404 → "model not available to this key" with Google's suggested replacement, "set VECTORSCOUT_MODEL_*"; 5xx retried once
by the SDK. Without `GEMINI_API_KEY` the SDK is not imported. On Google's
free tier, prompts may be used to improve Google's products; prompts hold only
public paper abstracts and the user's topic.

What one `ask` sends to **Claude** (`client.messages.create`):

| Field | Value |
| --- | --- |
| `model` | the tier's model |
| `system` | rules + style template, one text block with `cache_control: ephemeral` |
| `messages` | one user message: task + numbered evidence (+ the rejection reason on a retry) |
| `output_config` | `format`: the answer schema as strict JSON schema; `effort`: `low` (small) or `medium` (mid) |
| `max_tokens` | 4,000 (small) / 12,000 (mid): a cap that includes thinking; only tokens used are billed |
| `fallbacks` | `"default"` on Sonnet/Opus-tier models (server-side refusal fallback, beta header) |

No sampling parameters are sent (current models reject them). A retry is a
fresh single-turn request, never an edited conversation. Each attempt is a
`usage_log` row (`command = "<command>:ai"`, status `ok`, `rejected` or
`failed`). Without any credentials (no key, token, profile or `ant` config
folder) the SDK is not imported and `AIUnavailable` explains how to log in.

### 3.5 Recorder (`workflows/workspace.py`, P1; SQL in `storage/repos/sessions.py`)

```python
class Recorder:
    def begin_entry(self, typed_text: str, line_text: str | None) -> EntryHandle
    def record_step(self, entry: EntryHandle, step: StepResult) -> None   # step index counted per line
    def end_entry(self, entry: EntryHandle, status: str, last_output: Output | None) -> None
```

The executor is the only caller, so no command can skip recording.
`Workspace` implements it (it also owns the active path and session).

**What is recorded.** A line is one entry if it contains at least one
*recorded* command. Housekeeping commands (`help`, `exit`, `path`, `switch`,
`session`, `pin`, `recall`) set `CommandSpec.recorded = False`, so on their
own they are not entries and never create the automatic session; `note`
writes its own note entry. A line that starts with a recorded command but
fails to parse is kept as a `failed` entry with no steps.

**Session links.** A session is linked (`auto`) to the path of every entry
and step it records, and to the active path at `session new`. Switching
paths alone does not link the session.

**Which outputs become references.** An `Output` with
`sets_context = False` (confirmations such as `Noted as #3`, the
`session open` preview) is shown but does not replace the last output, so
`[1.2]` keeps pointing at the last real result.

## 4. The AI-call contract

### 4.1 Prompt layout

```text
system (cached with prompt caching; identical across calls of one command):
    VectorScout rules (grounding, no invented facts, cite with [S#])
    + the command's style template (tone, reading level, structure rules)
    + the answer schema (JSON)
user (changes per call):
    Task: <command> on <subject> (+ previous output summary for chained steps)
    Evidence:
      [S1] <title> — <publisher, date> — <chunk text>
      [S2] ...
    Answer as JSON matching the schema.
```

- Evidence is retrieved, numbered and passed in; the model never browses.
- The model's JSON is validated with pydantic (`ai/schemas.py`); on failure
  the validation error is sent back once; a second failure fails the step.
- Every `[S#]` in the answer must be one of the evidence IDs; the renderer's
  citation check enforces it again.
- Length limit = the template's `max_output_tokens`.

### 4.2 Model tier per use

| Use | Tier | Typical input / output tokens |
| --- | --- | --- |
| Plain-English translation (no pattern) | small | 1.5k (cached registry) / 60 |
| Disambiguation close call (batched) | small | 600 / 40 per item |
| Prerequisite check "A first, B first or neither" (batched ≤ 20 pairs; mid tier since P5: the small tier was not stable) | mid | 1.1k / 320 |
| Concept-link proposals (P5b: a concept and ≤ 5 of its prerequisites per call; once per concept) | mid | ~0.5k / ~1.5–2k (estimated) |
| Research of a concept the model does not know (P5b research graph; Wikipedia lead, ≤ 5 Tavily results per search, ≤ 4 stored sources) | mid | ~2–3k / ~500 per call; ≤ 2 calls and ≤ 2 Tavily credits |
| `scan`/`focus` shortlist (batched items) | small | 4–6k / 1.5k |
| `isolate`, `explain` | small | 2–3k / 400 |
| `learn`, `deep`, `working`, `compare`, `ask` | mid | 3–5k / 600–1,200 |
| `teach` lesson | mid | 3–4k / 800 |
| `expand`, `archive`, `whatif`, `scan week` | mid | 6–10k / 1,200 |

### 4.3 Caches, from cheapest to most expensive

1. **Output cache** (`output_cache`): concept-command results by (command,
   concept); reused in every path until the evidence changes.
2. **Story summaries** (`stories.summary_json`): a news story is summarized
   once.
3. **AI decisions** (`ai_decisions`): disambiguations, concept-link proposals and prerequisite
   checks, permanent.
4. **Translations** (`nl_translations`): plain-English requests seen before.
5. **Prompt caching**: the system block of every command.
6. **Batch API**: offline work (prerequisite checks for a large build) at
   lower cost when the user is not waiting.

## 5. External APIs

All calls go through `fetch/` (or `ai/providers/` for the model API) with the
limits in PLAN.md §4.3. Recorded responses for each live in
`tests/api/recordings/`.

| API | Endpoint(s) | Used by | Limit applied | Cache |
| --- | --- | --- | --- | --- |
| **arXiv API** | `GET https://export.arxiv.org/api/query?search_query=…&start=…&max_results=…&sortBy=…` (Atom XML) | `search`, `expand`, `archive`, `whatif` | 1 request / 3 s, one connection, global queue | Results stored as documents; identical query within 24 h not repeated |
| **arXiv RSS** | `GET https://rss.arxiv.org/rss/cs.AI` (also `cs.LG`, `cs.CL`) | `scan`, `focus` | Same arXiv queue; once per day per category | ETag / `next_poll_at` |
| **arXiv OAI-PMH** | `GET https://export.arxiv.org/oai2?verb=ListRecords…` | Only if bulk backfill is ever needed | Same arXiv queue | — |
| **Semantic Scholar** | `GET /graph/v1/paper/search?query=…&fields=…`; `POST /graph/v1/paper/batch?fields=…` (up to many IDs per call); `GET /graph/v1/paper/{id}/references` | `search`, prerequisite candidates (citation order), `archive` (year + citation filters), `whatif` | 1 / 3 s without key, 1 / s with key | Stored on documents; references cached in `fetch_log`-backed memo for 7 days |
| **Hugging Face Daily Papers** | `GET https://huggingface.co/api/daily_papers` | `scan`, `focus` | Every 6 h | `next_poll_at` |
| **RSS / Atom feeds** | e.g. `https://www.marktechpost.com/feed/` (parsed with feedparser, malformed feeds included) | `scan`, `focus`, `search` (stored posts) | robots.txt (a day's cache), `max-age`, 1 h floor, per-source interval; 1 request / s per host unless `Crawl-delay` says more | ETag / Last-Modified → 304; GUIDs |
| **Site pages** | the URL given to `source add`, once | `source add` discovery (`<link rel="alternate">`, then `/feed`, `/rss`, `/feed.xml`, `/atom.xml`, `/rss.xml`, `/index.xml`) | Same host limits; robots.txt | — |
| **WordPress REST** | `GET /wp-json/wp/v2/posts?per_page=…&_fields=id,date_gmt,link,title,excerpt,content` | `source add` when a site has no feed; polling such a source | Same host limits; robots.txt | Stored documents |
| **Wikidata** | `GET https://www.wikidata.org/w/api.php?action=wbsearchentities…`; `wbgetentities` (labels, aliases; `props=claims` for statements); SPARQL `https://query.wikidata.org/sparql` (build script only) | concept dictionary and bundled graph (build scripts), online lookup of unknown search topics (P3), statements of a concept outside the bundled graph (P5) | One connection; 1 request / 6 s without contact details in the user agent (Wikimedia: 10/min), 1 / s with `VECTORSCOUT_CONTACT` (200/min allowed); 429 honours `Retry-After` | Permanent in `concepts`, `aliases`, `edge_evidence`; lookups in `concept_lookups` (misses retried after 30 days) |
| **Tavily Search** | `POST /search` (basic depth, 5 results, no answer or raw content) | web results for concept research (P5b research graph), cited as sources | One request a second (free plan: 100 a minute); 429 → Retry-After backoff; 432/433 (credits used up) → research goes on without search | Results are kept only as the cited source of a link (title, URL); the key goes in the Authorization header, never in a URL or log |
| **Wikipedia (MediaWiki)** | `action=query&prop=extracts|links&redirects=1`, `list=search` | aliases (redirects, P3); article links and lead text for RefD and lead links (P5: build script for the bundle, one request per concept outside it) | Same Wikimedia limits as Wikidata; the redirect request is skipped if its slot is not free within 1.5 s | Link targets only, as graph evidence; no article text is stored |
| **Images** | URLs from feeds, WordPress `featured_media`, arXiv HTML figures | `doc` | Same host limits | Files in the documents folder |
| **Gemini API** (default provider) | `models.generate_content` (Gemini Developer API, API key) | every AI step | 5xx retried once; 429 reported at once (free-tier quotas) | §4.3 |
| **Anthropic Messages API** (option) | `POST /v1/messages`; Batch API for offline jobs | every AI step when `VECTORSCOUT_AI_PROVIDER=claude` | SDK retries with backoff on 429/529 | §4.3 |

## 6. Command flows

Each flow lists the steps in order. "R" = database reads, "W" = writes,
"Net" = external calls, "AI" = model calls.

### 6.1 Workspace and help (no AI)

| Command | Flow | R / W | Output |
| --- | --- | --- | --- |
| `help` | Registry → groups → tables of commands (status: ready / phase N), combinators, top examples | — | Tables; suggestions `help examples`, `help combinators` |
| `help <command>` | Find spec (or alias); unknown → close matches | — | Purpose, syntax, accepts, cost, status, examples |
| `help combinators` / `help examples` | Static data from `commands/examples.py` | — | Tables |
| `exit` | Raises ExitShell; the shell saves state | W `app_state` | Goodbye message |
| `path create <name>` | Check name free among active paths → insert → make active | W `paths`, `app_state` | `Created path <name> and switched to it.` |
| `path list [all]` | Active (or all) paths with document and session counts (concept counts from P5) | R `paths`, `session_paths`, `path_documents` (later `path_concepts`) | Numbered list (addressable: `switch > [2]`) |
| `switch` | Picker of active paths (arrow keys); then as `switch <name>` | R `paths` | — |
| `switch <name>` | Find path (case-insensitive) → set active | W `app_state` | `Switch successful: switched to <name> path` |
| `path merge <a> <b> as <c>` | DATABASE.md §4.2 in one transaction | W several | Summary of what was merged |
| `path restore <c>` | Reverse a merge | W | Summary |
| `session new <name>` | Insert session → set active → link to active path | W `sessions`, `session_paths`, `app_state` | Confirmation |
| `session open <name>` | Load session → restore `last_output_json` into `ShellState.last_output` | R `sessions` | Last 5 entries as a preview |
| `session list [all]` | Sessions linked to active path (or all) with entry counts and paths touched | R | Numbered list |
| `session show` | Entries `#1…#n` with first line of each output | R `session_entries`, `entry_steps` | Timeline |
| `session rename / delete` | Rename (unique among active); delete asks first, then hard-deletes | W | Confirmation |
| `session merge <a> <b> as <c>` | DATABASE.md §4.4 | W | Summary |
| `session link / unlink <s> <p>` | Insert/delete `session_paths` (`manual`) | W | Confirmation |
| `note "<text>"` | New entry `kind='note'` | W `session_entries` | `Noted as #n` |
| `pin [#n]` | Set `pinned` on the last entry or `#n` | W | `Pinned #n` |
| `recall [all] <concept>` | P1: text match on typed lines, notes and successful outputs in active sessions. From P3: resolve the name to a concept (exact, singular, then fuzzy) and match any of up to 25 of its names as whole words (acronyms of up to 6 characters case-sensitively), so `recall "RAG"` finds "retrieval-augmented generation" but not "average". `entry_concepts` joins in when entries record concepts (P6–P7) | R | Numbered list of entries with session, date, command |

### 6.2 `search "<topic>"` (P2; posts from P4)

```text
0. No active path → "Create one first: path create <name>" (nothing fetched)
   Start loading the embedding model and the AI SDK in the background
   (P3) topic not in the concept dictionary and not looked up before →
     Wikidata lookup in the background, alongside step 1                Net Wikidata (1–2), Wikipedia redirects (0–1)
1. Per provider (arXiv, Semantic Scholar):
     identical query in the last 24 h? → link its stored hits to the path  R searches, search_hits; W path_documents
     otherwise ask it (both in parallel, each in its rate limit)         Net arXiv API (1), S2 search (1)
       store new papers once, link all to the path                       W documents, identifiers, chunks, vectors, path_documents
       remember the search (only if the provider answered)               W searches, search_hits
     a provider that fails or is in backoff → a warning; the rest goes on
     (P4) stored posts from followed blogs that name the topic → linked to the path
     (P3) link concepts in the path's unlinked chunks (see 6.2.1)        R aliases; W mentions, concepts
   (P3) wait at most 3 s more for the topic lookup; accept it if named
     like the topic and about AI; add it and backfill older chunks        W concepts, aliases, mentions, concept_lookups
2. KnowledgeAPI.retrieve(topic, path, k=10)                              R chunks_fts, chunk_vectors
   nothing found → "Nothing in this path covers …" (no AI call)
3. AIClient.ask(search template, SearchSummary, evidence)                AI 1 × small
     check: every sentence cites [S#], and only evidence IDs
     rejected → asked once more with the reason; rejected again → "Summary not shown" (list still shown)
     no credentials → "Summary skipped. Set GEMINI_API_KEY…" (Claude: "Run `ant auth login`…"; list still shown)
4. Output: summary paragraph with [S#]; "Not covered" note; ItemList of papers
   (addressable [1]…); activity note (asked / reused / stored / path total / concepts recognised); warnings; Sources
5. Suggestions: foundation "<topic>", learn > [1], jargon "<topic>" (shown once those commands are built)
```

Papers from Semantic Scholar are kept only if they have an abstract and an
arXiv ID or DOI (the citation contract); arXiv papers link to their abstract
pages. Deduplication merges the same paper from both providers.

#### 6.2.1 Concept linking (P3, `ConceptWorkflow.link` → `KnowledgeAPI`)

```text
1. Dictionary: bundled seed (~555 concepts, ~4k aliases) + learned aliases;
   Aho-Corasick over normalized names, whole words, longest match;
   acronyms and mixed-case names match exact case; plurals generated;
   generic words ("model", "precision", "test") are never linked
2. Per chunk: strong hits → mention (method dictionary)
   weak hits (one ordinary word, two-letter acronym) → kept only when the
   chunk has ≥ 2 other single-meaning concepts and an AI context
3. Shared names ("CNN") → cosine(chunk vector, "label: description" vector)
     clear winner (≥ 0.30, margin ≥ 0.06) → method context
     otherwise a close call: cached decision? → method ai
                             else batched into one small-model call (≤ 12)   AI 1 × small (rare)
4. Acronym definitions "Long Form (LF)": known long form gains the acronym
   as an alias; unknown → provisional concept vs:<slug>
5. Save mentions per chunk and mark it linked; delete provisional concepts
   no mention backs
```

### 6.3 `scan`, `focus <topic>`, `scan week` (P4, week P10)

```text
scan:
1. FetchPipeline.poll_due(now)                                   Net only sources whose next_poll_at passed
     per host in parallel: robots (cached a day) → slot → conditional GET (304 = done) → adapter
   KnowledgeAPI.store_feed_items: store once, keyword-indexed only    W documents, chunks, document_sources
   prune arXiv-list papers older than 30 days that nothing used      W documents (delete)
2. build_stories(last 48 h): recent documents without a story (arXiv-list-only papers left out)
     embed their opening chunks (only those)                       W chunk_vectors
     cosine ≥ 0.90 to a story (new or from the last 14 days) → same story
     0.80–0.90 to an earlier story → new story with follows_story_id ("UPDATE: builds on ...")
     without vectors: identical normalized titles merge            W stories, story_documents
3. Rank stories with news in the last 48 h (no AI): (sources − 1) + source weight + 0.3·ln(1+upvotes)
   + recency; at most 2 per source in the shortlist of 8
4. Stories without a card → one batched AIClient.ask(scan template, StoryCards, opening chunks)
     one card per story: headline, why it matters, ≤ 5 details, category, relevance      AI 1 × small
     check: every story answered once, no invented IDs; rejected twice → cards skipped (titles shown)
     W stories.summary_json (never paid for again); concepts linked in the shortlist's documents
5. Output: 3–5 cards [1]..[5] (High and Medium first; Low only to reach 3) with source(s), date,
   category, "UPDATE: builds on …"; activity note; Sources (S1…)
6. Suggestions: deep > [1], jargon > [1] (once built), source list

focus <topic>: same step 1; documents of the last 7 days (arXiv lists included) whose text names
the topic or one of its concept's names (FTS phrase match) → stories for those → rank with a boost
for the best matches → cards as in step 4 → shows High and Medium only, never pads with unrelated
items; nothing matched → "Nothing from your sources in the last 7 days mentions …" (no AI call).

source add <url | feed URL | preset>: robots.txt → the page once → feed? use it : <link rel="alternate">
feeds → common paths → WordPress API; disallowed by robots → refused; show the latest 3 titles and ask;
confirmed → follow (next poll one interval away) and store the fetched items.   Net 2–4 requests

scan week (P10, as built; workflows/research.py): ScanWorkflow.refresh (sources due) → build_stories
(7 days) → rank (all of them, up to 40) → lead vectors (embedded where missing) → stories.trends: greedy
complete-linkage clustering (a story joins a trend only at cosine ≥ 0.80 to every member), trends of 2+
stories, strongest 5 → no trend: a note, no
call → one AIClient.ask (template=scan_week; at most 3 stories per trend as evidence; the task lists each
cluster's evidence IDs) → checked: one entry per cluster in order, each citing only its own stories →
cards [1]..[n] (output command 'scan'; cached as 'scan.week').
```

### 6.4 `foundation <topic>`, `core <domain>`, `jargon <concept>` (P5–P6)

```text
foundation (the graph part is built in P5: workflows/graph.py, GraphWorkflow.prerequisites):
1. KnowledgeAPI.resolve_concept(topic)                            R aliases (fuzzy, disambiguation)
     ambiguous → numbered choices ("neural network: [1] AI  [2] biology"), user picks
2. graph.ensure(): first use only → score the bundled evidence (data/graph.json.gz) → W concept_edges,
     edge_evidence (no network, no AI; about a second, once per database and per new bundle)
3. Concept outside the bundle and never built → FetchPipeline.concept_graph_data
     (Net Wikidata statements + Wikipedia links and lead: 2 requests, ~6–12 s without a contact)
     → score against the bundle → W concept_edges, edge_evidence, graph_builds
4. (P5b) The concept and up to 5 of its direct prerequisites without a proposal → one mid-tier `links`
     call a run (foundations and related concepts per concept, from the model's knowledge) → names
     resolved without network → combined with structure: agree → accepted; model only → accepted at
     0.6; structure guessed the other way → reversed; "related" → related_to, the guess rejected
     → W concept_edges, edge_evidence ('ai_proposal'), ai_decisions ('concept_links', kept for good)
     A concept the model does not know → Net Wikipedia lead (1 request) + R up to 4 stored sources →
     one mid-tier `links_sourced` call with citations; uncited items dropped (evidence 'ai_research',
     source = the cited page). No evidence → the structural graph stands.
5. Pending (uncertain) links into concepts without a proposal (the concept first, then the prerequisites
     just accepted, level by level, within the depth), not yet answered → batched mid-tier calls (≤ 20
     pairs each, at most 3 a run; leftovers continue on the next use) "A first, B first or neither" →
     W concept_edges (accepted, reversed or rejected; evidence 'ai_check'), ai_decisions (never asked twice)
6. graph.prerequisites(concept, depth=2) → recursive SQL read (DATABASE.md §9.1) → cycles dropped →
     learning order (knowledge/graph/order.py)                                  R only
7. (P6, workflows/maps.py) tree with numbered branches [1], [1.1]... in learning order; a learning-order
     line; each node: Wikidata description [S#], the model's "why", and where the link came from
     (AI · web source [S#] · Wikipedia intro [S#] · Wikidata [S#]); `--all` marks suggested links;
     revealed line by line in a terminal (≤ 0.4 s); each slow step above prints a progress line first
8. (P6) Suggestions: teach "<topic>", learn > [1], foundation > [1], jargon "<topic>" (built ones only)

core <domain>: resolve domain → graph.core_concepts (members from the hierarchy and the domain's
  links; scored by how many members build on each, document mentions, the domain's lead; no AI)
  → top 6 → numbered list: Wikidata description [S#], builds on, related, documents mentioning it.

jargon <concept>: GraphWorkflow.prerequisites(depth 1) = "must know first" (same confirmed view as
  foundation) → graph.relation_edges: part_of/subclass = "parts of it", related_to and concepts that
  build on it = "related" → one-liners from Wikidata descriptions and the model's stored notes
  ("alternative to transformer: …"); no AI call → three numbered groups, numbering continuous.
```

### 6.5 Concept commands: `isolate`, `learn`, `explain`, `deep`, `working`, `compare`, `ask` (P7)

One shared engine (`workflows/concept_commands.py`, `ConceptCommands`):

```text
1. Subject: a drill-down's concept ID, or the typed name resolved without network
   (ambiguous → picker; unknown → plain text). Cache key = concept ID, or "text:<normalized>".
2. Evidence (no AI):
     known concept → its Wikipedia introduction (concept_intros; fetched once, 1 Wikimedia request)
                     + up to 6 library-wide passages that mention it most (best passage per document)
     plain text    → KnowledgeAPI.retrieve(text, active path)
     ask           → KnowledgeAPI.retrieve(question, active path); needs a path
3. output_cache hit with the same evidence fingerprint → return it with a "Saved answer" note (0 AI)
   (--refresh skips this step)
4. No evidence → a note and a `search` suggestion (0 AI). Nothing is answered from memory alone.
5. AIClient.ask(template=<command>, schema=<Command>Answer, evidence, check)    AI 1 (tier per §4.2)
   check: main prose = every sentence cited; steps, sub-ideas, compare rows and ask details = at least
   one marker each; examples and analogies = markers optional; shape rules (working = 6 steps,
   deep = simple/intermediate/advanced, isolate = 1–2 examples, compare = 3–8 rows).
   A failing reply is asked once more with the problems; a second failure shows nothing.
6. Output in the command's layout (PLAN.md §3.5); Sources = cited evidence only
7. W output_cache (not ask); W path_concepts → 'learning' (single-concept commands, active path)
8. Suggestions: e.g. after learn: working, jargon, teach, foundation (built commands only)

compare <A> vs <B>: resolve both → up to 4 passages + intro for each → one call → table + summary
+ "Both build on" (shared prerequisites from the graph). Cached under "<A key>|<B key>".
```

### 6.6 `teach <concept>` (P8)

```text
(as built, `workflows/teach.py`)
1. Resolve the concept (a plain-text subject cannot be taught: no graph). In-progress run for it in
   this path → show its current lesson again (saved: 0 AI). --restart replaces it.
2. Plan: GraphWorkflow.prerequisites(depth 2, or 1 with --direct), confirmed links only (as `foundation`)
   → learning order → foundations at that depth, minus those 'learned' in this path; more than 6 →
   keep the closest, in learning order. Plan = [intro, foundations…, main]. W teach_runs
3. Lesson 1: output_cache 'teach.intro' or AI 1 × mid (TeachIntro: definition, picture; every sentence
   cited) + the foundation list [1]..[n] with concept IDs (learn > [n] works)
4. `continue`: write the next lesson first; only if it succeeds, W path_concepts → 'learned' for the lesson
   just finished (not lesson 1) and W teach_runs.current_index. A failed call leaves the course in place.
     foundation: output_cache 'teach.lesson' (<foundation>|<concept>) or AI 1 × mid (TeachLesson: lesson
       cited, connection to the main concept, example) with the names + one-line descriptions of the
       lessons already taught (not their text)
   `skip`: the next lesson is marked skipped (never written, never paid for) and the one after is shown.
5. Main lesson: 'teach.main' or AI 1 × mid (TeachMain: overview + 3–5 parts, each naming the foundations it
   builds on; names must be from the plan). Its fingerprint includes the plan.
6. `continue` after the last lesson: recap (no AI): learning order, each lesson's status (learned, skipped)
   → teach_runs.status 'completed'
`stop` keeps the run in_progress; `teach <concept>` or `continue` resumes it. Each lesson is one recorded
session entry (Phase 9's `doc` builds the course document from them).
```

### 6.7 `doc` (P9, as built)

```text
1. Scope from the form (PLAN.md §3.11): line outputs (else the last output) | #a-#b | pinned | session [journal]
   [name] | path. R session_entries + entry_steps.output_json via Workspace.timeline: steps with status ok
   only, entries ok or partial, notes; `doc`, `help` and `stop` outputs left out.
   doc path: every active session linked to the path, only the entries recorded in that path.
   A [n] reference before `doc` is refused (it would make one identical PDF per item).
2. study notes: subject → concept (KnowledgeAPI.resolve_concept, exact) → one group per concept (else per
   subject) → groups ordered by graph.foundations_among(covered concepts, 3 levels) with order.order_set
   (first-seen order otherwise) → the later of two outputs with the same command and title kept → notes go to
   the group whose concept they name, else after the output they followed. Path label per group when the
   session spans several paths. Order and note labels follow the timeline (entry numbers restart per
   session; a note's entry is shown as "<session> #n" when the document spans sessions).
   journal: one section per local day; each entry with #n, time and the command typed.
   outputs (line, last, entries, pinned): one section per output.
3. Diagrams (matplotlib): per foundation/core/jargon/teach output in output documents (a foundation tree
   keeps its shape; otherwise links from foundations_among); one map of everything covered in session and
   path documents; a timeline for dated timeline lists.
4. Images: cited source URLs → KnowledgeAPI.image_urls (stored documents' image_url) → at most 6, within 6 s:
   documents/.images cache, else FetchPipeline.fetch_image(url, seconds left) — the budget covers the
   robots.txt fetch, the host-slot wait and the download; the body streams and stops past 5 MB (a declared
   larger Content-Length is refused unread) →
   Pillow check, PNG, ≤ 1600 px → figure captioned with the source, its citation and a link. Failures listed.
5. documents.model.to_data: JSON for the template; sources numbered in reading order, one per URL, only
   what is cited; [S#] markers naming no source dropped.
6. documents.build: template + doc.json + assets in a temporary folder → typst.compile (bundled fonts) →
   documents/<title>.pdf (never overwriting) → W generated_docs → print the file path.
0 AI calls. The knowledge store (graph, concept lookup, images) is opened lazily; if it cannot be opened the
PDF is made without it and the confirmation says what was left out.
Figures: concept-map levels longer than 10 wrap into extra columns; every figure is scaled to fit the text
width and at most 8 in of height.
```

### 6.8 Research commands (P10, as built)

```text
Shared steps (workflows/research.py):
  papers(query): for arXiv and Semantic Scholar, a search from the last 24 h is reused (no request), else
  FetchPipeline.search_papers (both hosts in parallel, each within its limit) → store_documents (added_by =
  the command; linked to the active path) → remember_search.
  link: ConceptWorkflow.link(found documents) (dictionary; ambiguous names in one small call, as search).
  answer: ConceptCommands.answer → output_cache hit with the same evidence fingerprint → no call; else one
  AIClient.ask (mid), checked, asked again once → laid out, cited, cached. No evidence → a note, no call.
  A progress line (services.notify) before each search.

expand <concept>: papers(label) + stored posts naming it → link → Wikipedia intro + the 6 passages that
  mention the concept most (library-wide) + the 10 best keyword/vector matches (library-wide) → at most 2
  passages per source, 14 in all → ExpandAnswer (overview, 3–5 sections, open questions); check: every
  sentence cited, at least min(3, sources) different sources cited → ONE explanation (headings, no list).

archive <domain>: Semantic Scholar /paper/search with year=-<this year − 5> and minCitationCount=100
  (memo key "archive <year> <domain>", one request a day) → papers published by then, their opening
  passages (at most 12) + Wikidata-dated concepts: the domain and its key concepts (graph.core_concepts)
  that the stored sources mention, at most 6, each as evidence "<label>: <description>. Wikidata dates it
  to <year>." with its Wikidata URL → oldest first → ArchiveAnswer; check: each milestone cited, a year in
  its period within 2 years of the sources its "why it mattered" cites, between min(3, dated sources) and 8
  milestones → timeline items [1]..[n] sorted by period (concept_id where the name is a known concept).

whatif <idea>: Dictionary.scan(idea) → known concepts (single ordinary words skipped; at most 4; no AI) →
  idea of at most 6 words with 2+ concepts: papers(idea) (arXiv: one phrase) and papers("<A> <B>") for up
  to 2 pairs (arXiv: all:"A" AND all:"B"); otherwise ai_decisions('query_plan', sha256(idea)) hit, or one
  small `plan` call (SearchPlan: 2–3 searches of 2–6 words; checked, asked again once; failure → the fixed
  searches and a note) → papers(q) for each (arXiv: every word must appear) → fewer than 5 papers found:
  ONE broader small `plan` call (key 'broader|' + idea; searches different from those tried) → papers(q)
  for each; never a third round → stored posts naming each concept (at most 5) →
  link → library-wide retrieve(idea, k=10) + one Tavily search (3 results, one credit) when a key is set →
  WhatIfAnswer; check: related sources are evidence IDs, each cited in its relation; why cited; "already
  exists" / "exists partially" need related work; absolute novelty wording refused → IDEA, RELATED [1]..[n],
  STATUS, WHY, WHAT'S NEW, CONCLUSION + a note listing the queries and sources searched.

Calls: 1 mid per command (plus at most one small linking call, as search; whatif at most 2 small `plan`
calls, each remembered for good). Requests, cold: expand 2 (+1 for the Wikipedia intro the first time),
archive 1, whatif 2–12 (+1 Tavily); warm (same day): 0.
All answers: grouped markers ([S1, S5], [S2–S4]) are split into one marker per source before the check.
```

### 6.9 Plain-English input (P0 patterns, P7 AI)

```text
1. guidance.patterns.match → proposal (0 AI)
2. (P7, three words or more, or a question) normalize → nl_translations hit? → proposal (0 AI)
3. (P7) AIClient.ask(template=translate, schema=Translation, built commands' syntax in the task)
   → 1 small call, no retry; possible=false → no proposal
4. parse + bind the proposal (is_valid_line); invalid → never shown, never stored; help hint
5. W nl_translations (origin 'ai'); show "→ <command>" editable; Enter runs it through stages 3–11
   and counts the acceptance
```

### 6.10 `key` and `vectorscout --usage` (P11, as built)

```text
Start-up: Settings from the environment and .env only (no keyring: loading a backend takes ~0.5 s).
First use of the AI/fetch stack (the background warm-up while the user types): keys.with_stored → each key
  the environment does not set is read from the OS keyring (service "vectorscout", user = the key name:
  gemini, claude, tavily, semantic_scholar). The environment always wins. A broken keyring → a note in
  `key status`; .env keys still work.

Every typed line first: keys.looks_like_key → refused with a warning: not parsed, run, recorded, translated,
  echoed, or written to the history file (KeySafeHistory). It flags: a provider's key shape at a word start
  (AIza…, sk-ant-…, sk-…, tvly-…); any run of letters, digits, - and _ (split on everything else: quotes,
  dots, =, ;, >, brackets) with an unbroken 20+ character piece mixing letters and digits; `key set <name>
  <anything>` at the start or after ;, && or >; and `SOME_API_KEY=value` / `…TOKEN=` / `…SECRET=` lines.
  Slugs and model names (`mixture-of-experts-2024`, `all-MiniLM-L6-v2`) break into short pieces and pass.
  A never-recorded command (`key`) chained after a recorded one is stored with no arguments or output.

key status: a table of the four keys: set (environment or .env) / set (keyring) / not set; the provider and
  whether answers are on; web search on/off; Semantic Scholar own limit / shared pool. Never a key.
key set <name>: UI.secret (prompt_toolkit is_password; getpass in plain mode; no terminal → nothing read)
  → check (no spaces, 16–256 characters; an unusual prefix is confirmed first) → OS keyring → settings read
  again, the AI/fetch stack rebuilt on next use (no restart). A key also set in the environment: stored,
  with a note that the environment's value is used.
key remove <name>: confirm → delete → settings read again.
`key` is never a session entry; its usage_log rows carry only the command name and status.

vectorscout --usage [DAYS] (default 30): usage_log rows since then, grouped by command, status, model →
  per model template: calls (incl. answers sent back by a check), tokens per call, output per call, time per
  call, estimated cost at list prices (report.PRICES, dated; cached input at its price or, if unknown, as
  input); Tavily searches against the free 1,000. No network, no model call.
```

## 7. Combinator traces

**`foundation "RAG" > learn > [2]`**

1. Group 1, step 1 `foundation` (subject "RAG") → tree output O1, items `[1]…[5]`.
2. Step 2 `learn` with target `[2]`: resolved in O1 → item "Embeddings".
3. `learn` runs on "Embeddings" (cache or 1 mid call) → O2.
4. O1 and O2 both shown and recorded as steps 0 and 1 of one entry; session
   last output = O2.

**`jargon "RAG" > explain [*]`**

1. `jargon` → O1 with terms `[1]…[9]`.
2. `explain [*]` → 9 items > 5 → cost guard: "9 small-model calls (3
   cached). Continue?" → yes → 9 runs → `combine()` → O2 with sections per
   term and renumbered sources.

**`scan ; focus "quantization"`**

1. Group 1 `scan` runs (it may fail, e.g. offline).
2. `;` → group 2 runs anyway → `focus` uses stored stories if offline.

**`search "quantization" && foundation "quantization"`**

1. `search` fails (for example, no network and nothing stored) → `&&` skips
   `foundation`; the entry status is `partial`.

**`deep > [2] > isolate > [2.1]`**

1. `deep` target `[2]` resolved against the session's last output.
2. `isolate` target `[2.1]` resolved against `deep`'s output.

**`learn "RAG" && jargon "RAG" && working "RAG" && doc "RAG notes"`**

1. Three groups run in order, each succeeding.
2. `doc` receives `line_outputs` = [learn, jargon, working] → PDF.

## 8. Sequence diagrams

### 8.1 `search "quantization"`

```mermaid
sequenceDiagram
    participant U as User
    participant S as Shell/Executor
    participant W as workflows.search
    participant K as KnowledgeAPI
    participant F as FetchPipeline
    participant A as AIClient
    participant D as SQLite
    U->>S: search "quantization"
    S->>D: begin entry
    S->>W: run(topic, path)
    W->>K: retrieve(topic, path)
    K->>D: FTS + vector query
    W->>F: search_papers(topic)
    F->>D: reserve arXiv slot (3 s rule)
    F-->>W: SourceDocuments
    W->>K: store_documents(...)
    K->>D: one transaction: documents, chunks, vectors, path link
    W->>A: ask(search template, evidence S1..S10)
    A-->>W: SearchSummary (validated)
    W-->>S: Output
    S->>S: citation check, render
    S->>D: record step, usage
```

### 8.2 `teach "RAG"`

```mermaid
sequenceDiagram
    participant U as User
    participant T as workflows.teach
    participant K as KnowledgeAPI
    participant C as output_cache
    participant A as AIClient
    U->>T: teach "RAG"
    T->>K: prerequisites(RAG) + learning_order
    T->>C: intro cached?
    C-->>T: miss
    T->>A: intro lesson
    T-->>U: definition + foundations [1]..[n]
    loop each foundation on "continue"
        T->>C: lesson cached?
        alt miss
            T->>A: lesson(foundation, main=RAG, taught so far)
        end
        T-->>U: lesson panel (progress bar)
    end
    T->>A: main lesson (cached if seen)
    T-->>U: recap map (no AI)
```

## 9. Errors

| Situation | Where caught | User sees | Recorded status |
| --- | --- | --- | --- |
| Unclosed quote, dangling operator | parser | the parse message; nothing runs | entry `failed` |
| Unknown command (short input) | shell | `Unknown command 'serach'. Did you mean search?` | not recorded |
| Invalid argument in a later step | validator | `Only the first command ran: …` | `partial` |
| Unknown reference | executor | `Invalid reference` | `failed` |
| Command not built yet | executor | `scan is planned for Phase 4 and isn't built yet.` | step `failed` |
| No network | fetch | which source failed; stored data used where possible | step `ok` with a warning, or `failed` |
| 429 / 503 from a source | fetch | `Semantic Scholar asked us to slow down; not asking again for 2 min`; stored data is used | `fetch_log`, `host_limits` backoff; step `ok` |
| AI reply invalid twice | ai | `search`: the papers, with "Summary not shown: …" (the rejected text is never shown). Commands whose whole output is the answer (P7+): `The model's answer broke the answer rules twice; nothing was shown.` | `search`: step `ok`; others `failed` |
| Citation contract broken | renderer | `Output withheld: [S7] is cited but not listed in Sources.` | step `withheld` |
| No evidence found | workflow | "Nothing in your sources covers this yet. Try search "…"" | `ok` |
| Missing API credentials | ai | Gemini: `Set GEMINI_API_KEY in a .env file…`; Claude: `Run ant auth login, or set ANTHROPIC_API_KEY…`; free commands still work. `search` still collects and lists papers | `search`: `ok`; others `failed` |
| Unexpected exception | executor | short message; details in the log; the shell keeps running | `failed` |

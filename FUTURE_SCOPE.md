# VectorScout — Future Scope

**MVP first.** The goal is to ship the MVP described in `PLAN.md` (the
command-line Knowledge Navigation System, including `chat`, `teach` and
`doc`), evaluate it, and then extend it with the items below. None of this
is in the MVP build scope.

## 1. Frontend: a small chat and learning-tracker interface

A lightweight web UI on top of the same Knowledge API the CLI uses. The UI
adds no new logic of its own: it is a different front door to the same
commands.

### 1.1 Chat panel

- The MVP deliberately has **no chat mode** in the terminal: it would make
  VectorScout another chatbot and cost more per message (see `PLAN.md`
  §3.10). In the web frontend, a chat panel sits beside the concept map and
  learning tracker, where conversation complements the structure instead
  of replacing it.
- Same rules as the CLI: every reply grounded in the active path and cited;
  VectorScout commands usable from the panel (for example
  `/foundation "RAG"`); every message recorded in the current session;
  prompt caching and conversation compaction to control cost.
- Ask questions about papers and concepts (same as `vectorscout ask`).
- Answers show citations that link back to the source paper and passage.
- Typing a concept name offers "Show foundations" and "Show related" actions.

### 1.2 Learning tracker

- **My concepts:** the concepts the user has marked as learned, in progress or
  to learn.
- **Gap view:** for any concept, show only the foundations the user has not yet
  learned (the CLI's `foundation` output with learned concepts filtered out).
- **Reading list:** papers saved for later, with status (unread, reading,
  done) and personal notes.
- **History:** the user's past questions and the concepts they touched, so
  they can see how their understanding has grown over time.

### 1.3 Concept map view

- An interactive graph showing where a concept sits in the AI domain: its
  prerequisites, the concepts built on it, and related concepts.
- Nodes are coloured by the user's learning status (learned, in progress,
  unknown).
- Clicking a node opens its short explanation, its Wikipedia/Wikidata source
  and the papers that use it.

### 1.4 Trend feed

- New papers since the last visit, grouped by the concepts they introduce or
  use.
- "New concepts this week": terms that recently started appearing in many
  papers and are not yet in the graph.

## 2. Architecture constraints for the frontend

- The frontend calls the same Knowledge API as the CLI; no duplicate storage
  or retrieval logic.
- Graph and tracker views need **no LLM calls**; only chat answers and
  on-demand explanations spend tokens.
- Start with a single local web app (one user, local database). Accounts,
  syncing and hosting come later, if ever.

## 3. Connectors (MCP)

Connectors let VectorScout work with the tools the user already uses,
through the Model Context Protocol (MCP), in both directions.

### 3.1 VectorScout as an MCP client: bring knowledge in

Connect to the user's MCP servers so their content becomes VectorScout
sources, linked into the same concept graph:

- **Notes and documents:** Notion, Obsidian, Google Drive. A user's own notes
  on a concept show up next to papers and posts, and `teach` can build on
  what they already wrote.
- **Reference managers:** Zotero and similar, to import the papers a user
  has already collected into a path.
- **Code and discussions:** GitHub (repositories, issues and READMEs of the
  tools a paper describes), Slack or Discord channels where a team shares
  links.
- **Search and crawling services** that offer MCP servers (see the scraping tools below)
  as extra sources.

Commands (draft):

| Command | What it does |
| --- | --- |
| `connect add <name> <server>` | Adds an MCP server (local command or remote URL) and lists its tools |
| `connect list` | Shows connected servers, their status and what they provide |
| `connect remove <name>` | Disconnects a server |
| `connect sync <name>` | Pulls new items from that connector into the active path |

How it fits:

- Each connector is one more **source adapter** producing the same source
  document as papers and blogs, so linking, the graph, citations and `doc`
  work unchanged. Citations point back to the original note, page or issue.
- Connectors are **read-only by default**. Any connector action that writes
  or sends something asks the user first.
- Credentials are stored in the operating system's keyring, never in plain
  files or the database.
- Content from connectors is treated as data, never as instructions to the
  AI model.
- The same rate limiting and caching rules as the fetch pipeline apply.
- This is the first place where VectorScout calls tools it did not write.
  Keep it as a fixed workflow (`connect sync` → adapter → linking) rather
  than letting the model pick tools freely.

### 3.2 VectorScout as an MCP server: share knowledge out

Expose `search`, `foundation`, `jargon`, `teach` and `explain` as MCP tools
so other AI clients (for example an IDE assistant or a desktop chat app) can
query the user's knowledge graph and learning paths.

## 4. Other future items

- **Bring your own local model (Ollama):** let the user run VectorScout on a
  model of their choice through Ollama instead of the hosted API.
  - All model calls already go through one LLM adapter interface; add an
    `OllamaProvider` beside the hosted provider.
  - Configurable per task: for example, a small local model for
    disambiguation and prerequisite yes/no checks (zero API cost), with the
    hosted model kept for long explanations, or everything local for fully
    offline use.
  - A command such as `model use ollama:<model-name>` / `model use hosted`,
    plus `model list` to show installed Ollama models.
  - Supports quantized (GGUF) models, tying into the distillation and
    quantization research track.
  - The same evaluation suite (citation checks, prerequisite accuracy,
    latency) runs against the local model so quality can be compared with
    the hosted one before switching.
- **Other web search providers (Phase 5b follow-up):** Phase 5b searches
  the web through Tavily (PLAN.md Phase 5b, research graph). Claude's web
  search tool ($10 per 1,000 searches) could be offered as a second search
  node for users on the Claude provider. Gemini's Grounding with Google
  Search stays out: its terms forbid storing or learning from results
  (VectorScout_Development_Challenges.md §2.2).
- **YouTube videos as a source:** the user pastes a YouTube link and the
  video becomes a concept-learning source in the knowledge graph, like a
  paper or blog post.
  - Command such as `video "<youtube-url>"`.
  - Transcript: use the video's existing captions when available (free,
    fast); otherwise download only the audio and transcribe it with a speech
    model (a local Whisper model to avoid API cost).
  - The transcript is split into chunks that keep their timestamps.
  - One batched AI call summarizes the video and extracts its concept
    mentions; mentions go through the same linking pipeline as papers and
    blogs, and the video is stored as a `video` document.
  - Citations point to the exact moment: video URL with a timestamp (for
    example `...&t=754s`), so every claim can be checked by watching that
    part.
  - Optionally follow channels through their RSS feeds so new videos can be
    included in `daily`.
  - Respect YouTube's terms of service; keep transcripts for personal use
    and always link to the original video.
- **AI web-scraping tools for sites without feeds (to review before adding
  to the plan):** VectorScout reads open endpoints first (arXiv, Semantic
  Scholar, RSS/Atom, WordPress API). For sites that have none, a group of
  AI-oriented tools can fetch a page or crawl a whole site and return clean,
  LLM-ready Markdown or structured JSON. Most offer both a Python/HTTP API
  and an MCP server.

  | Tool | What it does | Cost model | Fit for VectorScout |
  | --- | --- | --- | --- |
  | **Crawl4AI** | Open-source crawler that turns pages and whole sites into clean Markdown; runs locally | Free, self-hosted | Best first choice: no API cost, keeps data local |
  | **Jina Reader** | Turns a single URL into Markdown with one HTTP call | Free basic tier, no key needed | Simplest option for occasional single pages |
  | **Firecrawl** | Hosted search, scrape, crawl, site map and schema-based JSON extraction; has an MCP server | Paid credits | If self-hosted crawling proves unreliable at scale |
  | **Apify** | Marketplace of ready-made scrapers ("Actors"), including a whole-site Website Content Crawler; hosted MCP server | Paid, pay-per-use | Site-specific scrapers for difficult sites |
  | **Bright Data** | Large scraping platform with an MCP server for search, scraping and browser automation | Paid, enterprise-oriented | Likely more than VectorScout needs |
  | **Tavily / Exa** | Search APIs built for agents: find pages on a topic, and Tavily also extracts content | Paid per request, with free tiers | A future "search the open web" source for `search` |

  How it would fit:
  - Added as one more **source adapter** that produces the same generic
    source document as papers and blogs, so linking, the graph and citations
    work unchanged.
  - Called from Python directly. MCP servers are meant for AI clients; VectorScout's
    own pipeline does not need MCP to use these tools.
  - First candidates: sources with no feed, currently Anthropic News and
    Engineering and DeepLearning.AI's The Batch (see `PLAN.md` §4.4).
  - Used only as a **fallback** after open endpoints, because crawling costs
    more time (and money, for hosted tools) and is more fragile.
  - Same rules as blogs: respect `robots.txt` and site terms, rate-limit,
    keep only needed fields, always link to the original.
  - Before adopting one, measure it on our own pages: extraction quality,
    tokens produced per page, latency and cost. Most published comparisons
    are written by the vendors themselves.
  - Prices, features and tool counts change often; check each vendor's
    current page at decision time.

  Sources: [Geekflare: web scraping MCP servers](https://geekflare.com/guides/web-scraping-mcp-servers/),
  [KDnuggets: web crawling tools 2026](https://kdnuggets.com/7-best-web-crawling-tools-and-apis-in-2026),
  [Rework: scraping APIs for LLMs](https://resources.rework.com/tools/ai-data-infra/best-web-scraping-apis-for-llms-2026),
  [MarkTechPost: search and fetch APIs for agents](https://www.marktechpost.com/2026/05/04/top-search-and-fetch-apis-for-building-ai-agents-in-2026-tools-tradeoffs-and-free-tiers/),
  [Braintrust: web search APIs and MCPs](https://www.braintrust.dev/articles/best-web-search-apis-mcps-ai-agents-2026).
- **Full-text ingestion:** parse full PDFs on demand for `explain <paper>`,
  beyond abstracts.
- **Spaced review:** suggest revisiting concepts the user learned a while
  ago, based on the tracker history.
- **Export:** export a learning path or concept map as Markdown or an image.
- **Typed related concepts:** label each related link with what it is,
  instead of one *related* category.
  - Kinds considered, in three groups:
    - **same level:** sibling or alternative, companion, variant;
    - **bigger picture:** parent field, background theory;
    - **in the world:** task or application, product or release, dataset
      or benchmark, problem or phenomenon.
  - A `related <concept> [kind]` command and `jargon`'s related group
    would show them grouped.
  - Why it is deferred: see `VectorScout_Development_Challenges.md` §2.4.
    Nine kinds overlap (companion or task, variant or product), and 39
    concepts are too few to measure each kind. Claude drafting the kinds
    would also make the answer key lean further toward one model family.
    The MVP keeps one *related* category.
  - If picked up:
    - score the three groups before the nine kinds;
    - the user labels a sample without seeing Claude's draft;
    - the model gives the kind in the call it already makes, and
      Wikidata's "instance of" statements give free hints;
    - take products and releases from Wikidata (dated), not the model's
      memory.

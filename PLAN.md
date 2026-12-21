# VectorScout — Build Plan

**VectorScout is a Knowledge Navigation System.** It gives learners and
researchers a foundation and a map for any topic in AI: what a concept is,
what has to be understood first, what is new, and how ideas connect. It
organizes knowledge hierarchically, from foundations to frontier, so the
time needed to learn something drops and nobody has to assemble their own
course or reading list.

It collects information from research papers and blogs (later videos and
connected tools), links the concepts in them to canonical identities, builds
a prerequisite knowledge graph, and teaches and answers with cited sources.
Each research path is a separate workspace.

> Status: approved plan; tech stack confirmed. This plan is the **MVP**.
> Everything in `FUTURE_SCOPE.md` comes after the MVP ships.
>
> Reference documents for building it: `docs/REPO_STRUCTURE.md` (code
> layout), `docs/API_FLOW.md` (how commands flow through the system),
> `docs/DATABASE.md` (schema). Progress is tracked in `PROGRESS.md`.

## 1. Decisions already made

| Topic | Decision |
| --- | --- |
| Product | A Knowledge Navigation System: foundations, maps and learning order first; news and answers second |
| Interface | One interactive CLI shell. No chat mode in the MVP: plain-English input is translated into commands, and every output suggests next steps (§3.10). A chat interface belongs to the later web frontend (see `FUTURE_SCOPE.md`) |
| Language | Python |
| AI model | Hosted API behind one provider-neutral client: Gemini by default, Claude as an option (Ollama later) |
| Orchestration | Fixed **workflows** in plain Python; one bounded **LangGraph** graph for concept web research (Tavily + Gemini, our own nodes, no LangChain wrappers; see §5) |
| Information sources | Papers and blogs in the MVP; videos and MCP connectors later. Every item is a generic *source document* with a type |
| How blogs are read | Open machine-readable endpoints (RSS/Atom XML, WordPress REST API, XML sitemaps); never HTML scraping in the MVP |
| Fetching etiquette | Every external request goes through one rate-limited fetch pipeline that follows each provider's published limits (§4) |
| Concept identity | Wikidata IDs (QIDs) as canonical IDs; provisional local IDs for new concepts, merged later |
| Knowledge graph | Node and edge tables in SQLite; graph algorithms in memory with NetworkX (§6) |
| Sharing across paths | Verified concepts, prerequisite links and concept explanations are shared by all paths; documents, history and progress stay per path |
| What `search` does | Free APIs fetch the documents; one AI call writes the cited summary. The AI model never fetches documents itself |
| Paths and sessions | Two separate entities. A **path** isolates one research or study topic (its documents and progress). A **session** records a stretch of the user's work as a chain of commands and outputs, and may span several paths. Sessions can be merged, sessions can be linked to paths, and paths can be merged (§3.8, §3.9) |
| Session memory | Sessions are the memory that `doc` builds documents from |
| Command set | Adapted from the user's earlier Gemini Gem ("AI Research Scouter"), plus `jargon`, `teach` and `doc` |
| Who writes code | Claude writes the code; the user reviews and directs |

## 2. Tech stack

Confirmed.

| Layer | Choice | Why |
| --- | --- | --- |
| Language and tooling | **Python 3.12**, managed with **uv** | Fast, reproducible environments and packaging |
| Interactive shell | **prompt_toolkit** | Prompt, history, tab completion, inline syntax hints, the `switch` picker |
| Terminal display | **Rich** | Banner, panels, tables, trees, the `foundation` animation |
| Command parsing | Custom, built on `shlex` | Quotes, references and the `>` / `&&` / `;` operators |
| Database | **SQLite + sqlite-vec** | One local file for documents, concepts, graph, vectors, caches and the fetch queue |
| Graph algorithms | **NetworkX** | Learning order, cycle detection, layouts |
| Embeddings | **fastembed** (small BGE model, local) | Free, no GPU |
| HTTP and retries | **httpx** (synchronous, with a small thread pool for parallel hosts) | Conditional requests, timeouts; retries and limits in our own fetch pipeline |
| Feed parsing | **feedparser** (RSS/Atom), WordPress REST JSON, **selectolax** (HTML to text) | Reads open endpoints instead of scraping |
| Paper sources | arXiv (API, RSS, OAI-PMH), Semantic Scholar API, Hugging Face Daily Papers API | Free and official |
| Concept sources | Wikidata, Wikipedia (MediaWiki API) | Canonical IDs, aliases, prerequisite candidates |
| Text matching | **rapidfuzz**, **pyahocorasick** | Concept matching without AI calls |
| AI model | **Hosted model API, provider chosen in config** (`VECTORSCOUT_AI_PROVIDER`): **Gemini** (default; `google-genai` SDK) or **Claude** (`anthropic` SDK), each a backend in `ai/providers/` behind one client. A small model for checks, extraction, short outputs and translating plain-English input into commands; a mid-tier model for teaching and explanations. Model IDs per provider set in config | Cost matched to the task; prompt caching (explicit on Claude, implicit on Gemini); batch APIs for offline jobs |
| Structured output | **pydantic** | Each command's AI reply is validated against its own schema before rendering |
| PDF output | **Typst** via the `typst` Python package; **matplotlib** for concept-map images | Good typesetting with images and tables; installs with pip on Windows, no system libraries |
| Testing | **pytest**, httpx's `MockTransport`, **pytest-benchmark** | Unit, API, latency and citation tests |
| Code quality | **ruff** | Linting and formatting |

**Not used, on purpose:** LangChain's model, tool and retriever wrappers, and
open-ended agents (§5; LangGraph runs only the bounded research graph); a
separate vector or graph database server; web scrapers. Each can be added
later only if a measured need appears.

## 3. User experience

### 3.1 Launching

- The user types `vectorscout` in a terminal.
- The shell prints a **VectorScout** banner with the tagline below it:
  **"From foundations to frontier."**
- On launch, VectorScout resumes the last session or asks for a new
  session name (§3.9).
- A prompt appears; the active path and session are shown in it:

  ```text
  vectorscout [path-name / session-name]>
  ```

### 3.2 Command syntax

- Commands are **case-insensitive**: `SCAN`, `scan` and `Scan` are the same.
- The argument can follow a space or a colon, and quotes are optional when
  the rest of the line is one argument: `focus: RAG`, `FOCUS RAG` and
  `focus "RAG"` all work.
- **Addressable output.** Structured outputs number their important concepts
  and sub-concepts as `[1]`, `[1.1]`, `[1.2]`. Only concepts are numbered.
  Later commands can target them:
  - one item: `[1.2]`
  - a range: `[1-3]`
  - every numbered item: `[*]`
- References point to the **most recent output** of the current session
  (restored when a session is reopened).
  An unknown reference prints `Invalid reference` and nothing else runs.
- **Citations use a different marker**, `[S1]`, `[S2]`, so they can never be
  confused with concept addresses.

### 3.3 Combinators

| Operator | Meaning |
| --- | --- |
| `>` | **Refine.** Each step works on the result of the previous step, left to right. With an address (`> [2]`) it targets that item; without one it targets the main subject of the previous output |
| `&&` | **And then.** Run the next command only if the previous one succeeded. Each command is independent |
| `;` | **Then, regardless.** Run both in order even if the first fails |
| `[*]`, `[1-3]` | **For each.** Run the command once per addressed item |

**Failsafe:** if any part of a chain is unclear or invalid, only the first
command runs and the problem is reported.

**Cost guard for "for each":** before running a command on more than 5 items,
VectorScout shows how many AI calls it will make (and how many are already
cached and free) and asks to continue.

### 3.4 Commands

#### Workspace

| Command | What it does |
| --- | --- |
| `path create <name>` | Creates a new, empty research path |
| `path list` | Lists all paths and marks the active one |
| `path merge <a> <b> as <name>` | Combines two paths into a new one: documents (deduplicated), progress and linked sessions; the originals are kept, archived (§3.8) |
| `switch` | Shows the list of paths and lets the user pick one |
| `switch <name>` | Switches directly; prints `Switch successful: switched to <name> path` |
| `source add <url>` | Follows any site: discovers its RSS/Atom feed or WordPress API automatically |
| `source list` / `source remove <name>` | Shows (with last fetch time and status) or removes followed sources |
| `help` | Lists every command, the combinators and examples (§3.6) |
| `help <command>` | Purpose, syntax, cost tier and examples for one command |
| `help combinators` / `help examples` | The combinator rules / the example combinations in §3.7 |
| `session new <name>` | Starts a new named session; every command from now on is recorded in it, whichever path is active |
| `session open <name>` | Reopens an earlier session and continues its chain |
| `session list` / `session list all` | Lists sessions linked to the active path / all sessions, with date, entries, paths touched and concepts covered |
| `session merge <a> <b> as <name>` | Combines two sessions into a new one, entries in time order; the originals are kept, archived (§3.9) |
| `session link <session> <path>` / `session unlink …` | Connects an earlier session to a path, so its entries and concepts count for that path too |
| `session show` | Shows the current session as a numbered timeline (`#1`, `#2`…) of commands and short output previews |
| `session rename <new-name>` / `session delete <name>` | Renames or deletes a session (delete asks for confirmation) |
| `note "<text>"` | Adds the user's own note to the session at this point |
| `pin` / `pin #<n>` | Marks the last output, or entry `n`, as important for documents |
| `recall <concept>` / `recall all <concept>` | Finds every entry that covered the concept, in sessions linked to the active path / in all sessions |
| `exit` | Leaves the shell; the session is saved |

#### Discovery (fetch, then one AI call)

| Command | Purpose | Behaviour |
| --- | --- | --- |
| `scan` | Latest important AI updates | Fetches sources that are due (§4), removes duplicates, ranks, and shows the top 3–5 simply. Everything fetched is stored and its concepts added to the graph |
| `scan week` | Weekly intelligence | Clusters the week's items and describes **what is changing** |
| `focus <topic>` | Updates on one topic | Like `scan`, strictly filtered to the topic; 3–5 items |
| `search "<topic>"` | Build up the path's library | Fetches papers and posts on the topic into the active path, with a short cited summary |

#### Map (graph; no AI calls once a concept is built)

| Command | Purpose | Behaviour |
| --- | --- | --- |
| `foundation <topic>` | What to learn first | The topic in the centre with numbered prerequisite branches, drawn with a short animation; `foundation > [1.2]` drills down |
| `core <domain>` | Key ideas of a domain | The 4–6 concepts that recur most across sources: name, what it is, why it exists, where it is used, related ideas |
| `jargon <concept>` | The vocabulary of a concept | Numbered list of the technical terms tied to the concept, each with a one-line meaning, grouped as *must know first*, *parts of it* and *related*. Built from the graph (prerequisites, parts, aliases, terms that co-occur in sources); one cached call writes the one-liners |

#### Concept (one AI call on stored context; cached across paths)

All accept a concept name or an address.

| Command | Purpose | Behaviour |
| --- | --- | --- |
| `isolate <concept>` | One idea clearly | The core idea only, simply, with 1–2 examples; no other concepts mixed in |
| `learn <concept>` | Beginner-friendly | What it is → how it works → example → where it is used; no jargon |
| `explain <concept>` | Simplify further | Very simple terms and analogies; short |
| `deep <concept>` | Technical depth | Simple → intermediate → advanced, step by step; uses **current context only** |
| `working <concept>` | How it works | Six short chronological steps; no theory dump |
| `compare <A> vs <B>` | Two ideas side by side | Structured differences; shared and different prerequisites from the graph |
| `ask "<question>"` | Free-form question | Answer from the path's sources, with citations |

#### Teaching (a guided workflow)

| Command | Purpose | Behaviour |
| --- | --- | --- |
| `teach <concept>` | Learn a concept from its foundations up | 1. A simple definition and a one-paragraph picture of how it works. 2. The list of its foundational concepts, in learning order. 3. Each foundation taught in turn, each lesson linked to what came before and to the main concept ("this is the part of RAG that…"). 4. The main concept taught fully, naming which foundation each part relies on. 5. A short recap map. Lessons come one at a time; the user types `continue`, `skip` or `stop` |

#### Research (search all sources, then one AI call)

| Command | Purpose | Behaviour |
| --- | --- | --- |
| `expand <concept>` | Everything about a concept | Searches **all sources** and combines them into **one** cited explanation; no article dumps |
| `archive <domain>` | How the field got here | Older foundational ideas and how they evolved: concept, why it mattered, what came next, time period |
| `whatif <idea>` | Does this already exist? | Splits the idea into concepts, searches related work, returns a status (exists / partially / new combination / possibly novel) with reasoning and the sources searched |

#### Output

| Command | Purpose | Behaviour |
| --- | --- | --- |
| `doc "<title>"` | Make a PDF | Builds a formatted PDF from the outputs before it on the same line, the last output, selected session entries, or a whole session, with images, concept maps and a bibliography (§3.11) |

**`deep` versus `expand`:** `deep` uses only what is already in context
(cheap); `expand` searches all sources (costs fetching).

### 3.5 How AI replies are rendered

AI replies are never printed as raw text. Each command has:

- **An answer schema.** The model returns structured JSON for that command
  (for example `working` returns exactly six steps; `learn` returns four
  sections; `compare` returns rows of differences). pydantic validates it;
  an invalid reply is retried once, then reported.
- **A style template.** Tone, reading level and length limit change by
  command: `explain` is short with analogies; `learn` is friendly with no
  jargon; `deep` is technical and builds up in stages; `teach` is patient,
  one idea per lesson. The length limit is also a token limit, so it
  controls cost.
- **A renderer.** Rich turns the validated reply into the right layout:

| Command | Layout |
| --- | --- |
| `scan`, `focus` | One card per item: headline, why it matters, details, source, category, relevance |
| `learn` | Four titled sections |
| `isolate`, `explain` | One panel with the idea and the examples or analogy highlighted |
| `deep` | Numbered levels: simple → intermediate → advanced |
| `working` | Numbered step list `[STEP 1]` … `[STEP 6]` |
| `compare` | Side-by-side table |
| `foundation`, `core`, `archive` | Tree or timeline with numbered nodes |
| `jargon` | Grouped table: term, one-line meaning, address |
| `teach` | Lesson panels with a progress bar ("Lesson 3 of 6: Embeddings") |
| `whatif` | The labelled sections IDEA, RELATED, STATUS, WHY, WHAT'S NEW, CONCLUSION |

- Long replies **stream** as they arrive; numbered addresses and citations
  are shown in distinct colours; every output ends with its **Sources**.
- A plain-text fallback is used when the terminal does not support colour or
  the output is piped to a file.

### 3.6 What `help` shows

`help` prints, in this order:

1. Every command, grouped as in §3.4, with a one-line description and its
   cost tier (free / one call / fetch + call).
2. The combinators (§3.3) with one example each.
3. A short list of the most useful combinations (§3.7), with
   `help examples` for the full list.

`help <command>` shows the command's purpose, syntax, what it accepts
(concept, address, domain), cost tier, and 2–3 examples, including at least
one with a combinator.

**Planned for 1.1:** the same content in a panel opened with **F1** (or
**Ctrl+/**), without leaving the line being typed (§3.14, Phase 12).

### 3.7 Example combinations

#### Learning a new concept

| Line | What happens |
| --- | --- |
| `teach "RAG"` | Full guided lesson: definition, foundations in order, then RAG itself |
| `foundation "RAG" > learn > [2]` | Show RAG's prerequisite map, then a beginner explanation of prerequisite 2 |
| `foundation "RAG" > teach > [1.2]` | Teach one prerequisite from its own foundations up |
| `jargon "RAG" > explain [*]` | List RAG's technical terms, then explain every one simply |
| `jargon "transformers" > deep [1-3]` | Deep technical explanations of the first three terms |
| `learn "attention" && working "attention"` | Beginner explanation, then step-by-step mechanics |
| `isolate "embeddings" > explain` | The core idea, then simplified further with analogies |
| `deep "attention" > isolate > [2.1]` | Go deep, then focus on one sub-idea of the deep explanation |

#### Keeping up

| Line | What happens |
| --- | --- |
| `scan` | Top 3–5 updates from all sources |
| `scan > deep > [2]` | Today's updates, then a technical deep dive on item 2 |
| `scan > jargon > [1]` | The new terms needed to follow update 1 |
| `focus "agents" > isolate > [1]` | Agent updates, then the core idea of the first one |
| `scan ; focus "quantization"` | General updates, then quantization updates even if the scan fails |
| `scan week > expand > [1]` | This week's trend clusters, then everything about the first trend |

#### Mapping a field

| Line | What happens |
| --- | --- |
| `core "computer vision" > teach > [1]` | The field's key concepts, then a full lesson on the first |
| `archive "NLP" > deep > [3]` | How NLP evolved, then depth on the third milestone |
| `core "reinforcement learning" > jargon [*]` | The vocabulary of every key concept in the field |
| `compare "LoRA" vs "QLoRA" > jargon` | The differences, then the terms both rely on |

#### Research and ideas

| Line | What happens |
| --- | --- |
| `search "quantization" && foundation "quantization"` | Collect papers into the path, then show the prerequisite map |
| `whatif "RAG with a prerequisite graph" > expand > [2]` | Novelty check, then everything about the closest related work |
| `expand "mixture of experts" > working` | Everything about MoE, then how it works step by step |

#### Making documents

| Line | What happens |
| --- | --- |
| `teach "RAG" > doc "RAG course"` | The full lesson as a PDF with the concept map and sources |
| `learn "RAG" && jargon "RAG" && working "RAG" && doc "RAG notes"` | Three outputs combined into one PDF |
| `scan week > doc "Weekly AI brief"` | The week's trends as a PDF brief with images from the posts |
| `foundation "transformers" > learn [*] > doc "Transformer foundations"` | Every prerequisite explained, compiled into a study guide |
| `doc session "RAG study notes"` | The whole current session as structured study notes, organized by concept |
| `doc session journal "Week 1"` | The whole session as a dated learning journal, in the order it happened |
| `doc pinned "RAG essentials"` | Only the pinned entries and notes |
| `doc #3-#7 "Embeddings deep dive"` | Session entries 3 to 7 |
| `recall "attention" > doc "Everything I learned about attention"` | Every entry on attention across the path's sessions |

### 3.8 Paths

- Every user starts with an empty database and no sources.
- A path **isolates one research or study topic** so the user can go deep
  on a single subject: its own documents, search history and learning
  progress. Retrieval for commands uses only the active path's documents.
- Paths and sessions are separate: a path does not own sessions; sessions
  are linked to the paths they touched (§3.9).
- **Merging paths:** when two topics turn out to belong together,
  `path merge <a> <b> as <name>` creates a new path with:
  - the documents of both, with duplicates removed;
  - the learning progress of both (the most advanced status wins per
    concept);
  - links to every session linked to either path.

  The original paths are kept, **archived** (hidden from `path list`, shown
  with `path list all`), so a merge can be undone with `path restore`.
  Merging makes no AI calls.
- Verified concepts, prerequisite links and concept explanations are shared
  by all paths and never paid for twice. What each path *sees* is limited to
  its own documents and concepts.
- **Default graph (to design later):** the concepts collected by `scan` from
  the default sources form a default graph available to the user.

### 3.9 Sessions: the learning memory

Every command runs inside a **session**: a named, recorded stretch of the
user's work (for example `week-1-basics`). A session is its own entity, not
part of a path:

- A session can **span several paths**. Each entry records the path that was
  active when it ran, so the user can `switch` paths mid-session and the
  chain stays intact.
- A session is **linked** to every path it touched, automatically. The user
  can also link an earlier session to a path by hand
  (`session link <session> <path>`) when they realize it is relevant there.

- **Naming:** the user names sessions freely with `session new <name>`. If
  they start typing commands without one, VectorScout creates a session
  named by date (for example `2026-12-19`) that can be renamed later.
- **What is recorded**, as one ordered chain of numbered entries (`#1`,
  `#2`…):
  - the full line typed, including combinators, and how it was split into
    steps;
  - each step's structured output (the validated reply, not just screen
    text), its citations and sources, and the concepts it covered;
  - plain-English input together with the command it became, `note` text
    and `pin` marks;
  - time, model used, tokens and latency.

  Failed commands are kept in the timeline for completeness but left out of
  documents.
- **Continuing:** `session open <name>` restores the session, including its
  last output, so references like `[1.2]` work again where the user left
  off.
- **Entry references:** session entries use `#n` (`#3`, `#3-#7`), so they
  never clash with concept addresses `[1.2]` or citations `[S1]`.
- **Merging sessions:** when the user realizes an earlier session continues
  the current one, `session merge <a> <b> as <name>` creates a new session
  with both chains in time order (entries renumbered, original numbers kept
  for reference), the union of their path links, and both sets of notes and
  pins. The originals are kept, **archived**, so the merge can be undone with
  `session restore`. A merged session can be turned into a document like any
  other.
- **Memory across sessions:** `recall <concept>` searches the sessions linked
  to the active path; `recall all <concept>` searches every session. Concepts
  covered in a session feed the learning progress of the path each entry
  ran in.
- **Cost:** recording, `session show`, `recall` and building documents from
  sessions need no AI calls; documents reuse the outputs already stored.
- **Privacy:** sessions are stored only in the local database.

### 3.10 Guidance: no commands to memorize

VectorScout has **no chat mode**. A chat window would turn it into another
chatbot: unstructured replies, a growing conversation resent on every
message, and a second interface beside the command line. Instead, the one
prompt helps the user find the right command. Free-form questions use
`ask`, which is grounded, cited, recorded and one call.

**1. Plain-English input becomes commands.** If a line is not a valid
command, VectorScout works out the command (or chain) the user meant, shows
it, and runs it only after confirmation:

```text
vectorscout [rag / week-1]> what do I need to know before learning RAG?
→ foundation "RAG"        [Enter: run   e: edit   Esc: cancel]
```

- **Free first:** common patterns are matched without AI, for example
  "what is X" → `learn X`, "how does X work" → `working X`, "X vs Y" →
  `compare X vs Y`, "explain X simply" → `explain X`, "what's new in X" →
  `focus X`, "teach me X" → `teach X`.
- **Then one small-model call** for anything else. The command registry is
  sent as cached instructions, so the call is short. The reply must parse
  as valid VectorScout commands; anything else is rejected and the user sees
  `help`.
- **Teaches the syntax:** the real command is always shown before it runs,
  so the user learns it by using it.
- **Recorded:** the session stores both what was typed and the command it
  became.
- A setting can skip the confirmation for translations the user has accepted
  several times before.

**2. Next-step suggestions (free).** After each output, one line suggests
2–3 useful follow-ups, chosen from the graph and the command just run, with
real addresses filled in:

```text
Next: teach > [1]  ·  jargon "RAG"  ·  learn > [2]
```

This is how users discover combinators without reading `help`. Suggestions
can be turned off.

**3. Completion and hints (free).** Tab-completion for command names,
concept names already in the graph, path and session names, and addresses
from the last output. A short syntax hint appears below the prompt while a
command is typed (for example `compare <A> vs <B>`).

### 3.11 `doc`: PDF documents

- **What goes in**, chosen by the form of the command:

| Form | Contents |
| --- | --- |
| `... > doc "<title>"` or `... && doc "<title>"` | The outputs produced earlier on the same line |
| `doc "<title>"` | The session's last output |
| `doc #3-#7 "<title>"` | Selected session entries |
| `doc pinned "<title>"` | Pinned entries and the user's notes |
| `doc session "<title>"` | The whole current session as **study notes**: entries grouped by concept and ordered foundations first (using the prerequisite graph), duplicates merged, the user's notes placed next to the concept they belong to |
| `doc session journal "<title>"` | The whole session as a **learning journal**: chronological, with dates and the exact commands typed |
| `doc session <name> "<title>"` | Any other session (including a merged one), in either format |
| `doc path "<title>"` | Every session linked to the active path, as one set of study notes for that topic |

- Session documents open with a contents page and a concept map of
  everything the session covered, and close with a bibliography. When a
  session spans several paths, each section is labelled with its path.
- The PDF keeps the on-screen structure: headings, numbered concepts, step
  lists, tables, lesson sections.
- **Images:**
  - concept maps and timelines drawn from the graph (matplotlib), so every
    `foundation`, `core` and `teach` document has a diagram;
  - images published with the sources (a feed item's image, a WordPress
    post's featured image, figures from arXiv's HTML version of a paper),
    each with a caption naming the source and a link.
- Every PDF ends with a bibliography built from the citations.
- Fetched images are for the user's personal use and always attributed;
  VectorScout never re-hosts them.
- Saved to a `documents/` folder in the user's VectorScout data directory;
  the path is printed when done.

### 3.12 Answer rules for every AI-backed command

- Built only from retrieved sources, never from the model's memory alone;
  if nothing relevant is found, say so instead of guessing.
- No invented updates: every item in `scan` and `focus` is a real, stored
  document.
- "Simplify" requests apply only to the item named.
- Outputs are structured and navigable, not chatbot-style replies.

### 3.13 Cost tiers

| Tier | Commands | AI calls |
| --- | --- | --- |
| Free | Next-step suggestions, completion, pattern-matched plain-English input, `path`, `switch`, `source`, `help`, `foundation`, `core` and `jargon` once built | 0 |
| One small-model call | `scan`, `focus`, `isolate`, `explain`; plain-English input that no free pattern matches | 1, batched where possible |
| One mid-model call | `learn`, `deep`, `working`, `compare`, `ask`, `scan week` | 1 |
| Fetch and one call | `search`, `expand`, `archive`, `whatif` | 1, plus rate-limited fetching |
| One call per lesson | `teach` | 1 per concept taught, reusing cached `learn` results; only the lessons actually viewed are paid for |
| Free after the calls before it | `doc` | 0 (only layout and images) |
| Free | `session` (including merge and link), `path merge`, `note`, `pin`, `recall` | 0 |

**Caching:** concept explanations are cached globally by (command,
concept) and refreshed when new sources about that concept arrive. Asking
`learn RAG` a second time, in any path, costs nothing; `teach RAG` reuses
any lessons already generated.

**Usage display:** the right end of the shell's bottom toolbar always shows
what this machine has used, for example
`Gemini 48.2k tok today · Tavily 37/1000 this month`; the syntax hint keeps
the left side.

- **Model tokens:** input plus output tokens from `usage_log` since local
  midnight. The label names the active provider (Gemini or Claude).
- **Tavily searches:** this calendar month's searches against the free
  allowance (1,000 credits; one basic search is one credit). Each search is
  written to `usage_log` (model `tavily-basic`, no tokens), because
  `fetch_log` is pruned after 30 days.
- **Missing keys:** the Tavily part reads `Tavily off` when no key is set,
  and the model part reads `AI off` when no AI key is set.
- **Counts are local:** they cover only this installation. Neither Google
  nor Tavily is asked, so the display costs nothing; a key shared with
  other tools uses more than it shows. Help says this.
- **Speed:** the toolbar reads one cached pair of numbers, refreshed after
  each command, not on every keystroke.

### 3.14 The command panel (F1), planned for 1.1

Added 2026-12-21, after the MVP; built in Phase 12. `help` prints a long
list into the scrollback, and the bottom toolbar shows only the command
being typed. A key combination opens a panel with every command and the
combinators, without leaving the line being typed.

- **Key:** **F1** opens the panel. **Ctrl+/** does the same, for terminals
  that keep F1 for themselves (VS Code's integrated terminal opens its own
  command palette on F1). Most terminals send Ctrl+/ as Ctrl+_, so both are
  bound. Phase 12 checks the keys in Windows Terminal, the VS Code terminal,
  macOS Terminal and iTerm2, and the docs name only the keys that work.
- **What it shows**, in `help`'s order (§3.6):
  1. every command, grouped as in §3.4: syntax, a one-line explanation,
     cost tier, and "planned" for a command not built yet;
  2. the combinators (`>`, `&&`, `;`, `[*]`/`[1-3]`) with what each means and
     one example;
  3. the reference forms (`[2]`, `[1.2]`, `[1-3]`, `[*]`, `#4`, `#3-#7`, `[S1]`);
  4. one line with the panel's own keys.
- **One source:** the panel is drawn from the same registry and
  `commands/examples.py` as `help`, so the two can never disagree (a test
  compares them).
- **Moving around:** Up/Down and PgUp/PgDn scroll; typing filters the list
  by command name or by words in the explanation; **Enter** closes the panel
  and puts the selected command's syntax into the prompt, **without running
  it**; **Esc** (or F1 again) closes it and leaves the typed line exactly as
  it was.
- **Cost and recording:** free: no AI call, no request, nothing recorded in
  the session. It opens in under 100 ms (§10).
- **Where it does not exist:** `--plain`, one-shot `-c`, and terminals
  without full console support (the plain prompt, e.g. Git Bash's mintty)
  have no key bindings; `help` remains the way there. The toolbar's left
  side shows `F1: commands` while the line is empty, and `help` mentions the
  key.

## 4. Data fetching pipeline

One pipeline handles **every** external request: feeds, paper APIs,
Wikidata, Wikipedia and images. No command fetches on its own.

### 4.1 Stages

1. **Source registry** (`sources` table): URL, type (RSS, Atom, WordPress
   API, arXiv, Hugging Face, Semantic Scholar…), host, poll interval,
   `next_poll_at`, last ETag and Last-Modified, failure count, status.
2. **Scheduler:** picks only the sources that are due. `scan` triggers it;
   if everything was fetched recently, `scan` uses stored items and costs
   nothing.
3. **Per-host rate limiter:** a queue per host with that provider's limit
   (§4.3). Limits are stored in SQLite, so they hold across commands, chains
   and restarts; two shells cannot double the rate.
4. **Fetcher:** httpx with conditional requests (`If-None-Match`,
   `If-Modified-Since`). A `304 Not Modified` costs the server almost
   nothing and costs us nothing to process.
5. **Adapters:** one parser per source type turns responses into the same
   *source document* (title, URL, date, author, text, tags, image URL).
   Adding a new kind of source means adding one adapter.
6. **Normalizer and deduplication:** canonical URLs, feed GUIDs and content
   hashes stop the same item being stored twice; similar stories from
   different sources are merged.
7. **Enrichment queue:** embedding (local), concept linking (free), then
   batched AI calls for summaries and concept mentions.

### 4.2 `source add <url>`

Works with any site, for example MarkTechPost or KDnuggets:

1. If the URL is already a feed, use it.
2. Otherwise read the home page once and look for the
   `<link rel="alternate" type="application/rss+xml">` tag.
3. Try the common feed paths (`/feed`, `/rss`, `/feed.xml`, `/atom.xml`) and
   the WordPress API (`/wp-json/wp/v2/posts`).
4. Check `robots.txt`; refuse if the feed path is disallowed.
5. Fetch once, show the latest three titles, and ask the user to confirm.

### 4.3 Politeness and rate limits

**General rules for every host:**

- One connection per host at a time; at most 4 hosts fetched in parallel.
- Respect `robots.txt`, including any `Crawl-delay`.
- Respect `Cache-Control: max-age`: never fetch a feed again before its
  cache time expires.
- Minimum gap between polls of the same feed: 1 hour, whatever the user
  asks; default intervals per source are below.
- On `429` or `503`: honour `Retry-After`; otherwise back off exponentially
  (1, 2, 4, 8… minutes, up to 6 hours) with random jitter. After repeated
  failures the source is paused and shown as such in `source list`.
- A clear, generic user agent naming VectorScout. Wikimedia requires a
  contact in the user agent; the user can set one in config, and nothing
  personal is sent unless they do.
- Request only needed fields where the API allows it (WordPress `_fields`,
  Semantic Scholar `fields`).

**Provider-specific limits** (from each provider's documentation; limits can
change, so they live in config and are re-checked before release):

| Provider | Published rule | VectorScout behaviour |
| --- | --- | --- |
| **arXiv** (API, RSS, OAI-PMH) | No more than **one request every 3 seconds**, **one connection at a time**, counted across all machines you control. Use `export.arxiv.org` for programmatic access. OAI-PMH is the preferred way to bulk-copy metadata. Metadata is CC0; e-print content may be stored for personal or research use, but not served to others. Link users to arXiv abstract pages. Do not present the project as endorsed by arXiv | A single global arXiv queue with a 3-second minimum gap; new `cs.AI` / `cs.LG` / `cs.CL` papers via the daily RSS feed (one request per category per day); searches as API queries with many results per request; results cached and never re-requested; PDFs only fetched for `explain`-style commands, kept locally, never redistributed; output links to `arxiv.org/abs/…` |
| **Hugging Face** (Daily Papers API `/api/daily_papers`) | General Hub API limits per 5-minute window; anonymous users get the lowest quota | Poll every 6 hours; one request per poll; honour 429 |
| **Wikimedia** (Wikidata, Wikipedia; policy 2026) | Clients without contact details in the user agent: **10 requests per minute**; with a compliant user agent (`Name/version (comment; contact) lib/version`): 200 per minute. Serial requests, at most 3 at once. On 429 honour `Retry-After`, or wait at least 5 s | One request every 6 s per host by default; one per second when the user sets `VECTORSCOUT_CONTACT` (an email or URL they choose); one connection per host; lookups cached permanently, misses retried after 30 days; a search waits at most 3 s for a lookup and settles it on a later search |
| **Semantic Scholar** | Unauthenticated requests share a pool (documented as about 100 requests per 5 minutes); a free API key gives a dedicated rate (about 1 request per second) | Use the batch endpoint (many papers per request); support an optional free API key in config; at most 1 request per second with a key, 1 request per 3 seconds without |
| **Wikidata / Wikipedia** | User-agent policy; limits on concurrent queries | Results cached permanently (concepts change rarely); one connection |
| **Blogs and feeds** | Each site's `robots.txt` and cache headers | Rules above |

### 4.4 Default sources

Every new user starts with these five blogs plus the paper sources. Checked
on 19 December 2026: all five respond with a valid feed, none sets a
`Crawl-delay` or blocks its feed in `robots.txt`.

| Source | Endpoint | Cache headers | Default poll |
| --- | --- | --- | --- |
| **MarkTechPost** (AI news) | RSS `marktechpost.com/feed/`; WordPress API for backfill | ETag, Last-Modified; CDN cache `max-age` 4 h | Every 4 h |
| **KDnuggets** (tutorials, practical ML) | RSS `kdnuggets.com/feed`; WordPress API for backfill | ETag, Last-Modified | Every 6 h |
| **Hugging Face Blog** (open models and tooling) | RSS `huggingface.co/blog/feed.xml` | ETag | Every 6 h |
| **OpenAI News** (lab releases) | RSS `openai.com/news/rss.xml` | None (no ETag, `max-age=0`); compared by item GUIDs | Every 6 h |
| **Ahead of AI, Sebastian Raschka** (research explained) | Substack RSS `magazine.sebastianraschka.com/feed` | ETag | Every 24 h |

**Paper sources:** arXiv daily RSS for `cs.AI`, `cs.LG`, `cs.CL`; Hugging
Face Daily Papers; Semantic Scholar for citations and search.

**Ready-to-add presets** (also checked and working):

- BAIR Blog (`bair.berkeley.edu/blog/feed.xml`)
- Google Research Blog (`research.google/blog/rss/`)
- Latent Space (`latent.space/feed`)
- Import AI (`importai.substack.com/feed`)

**No feed found** at the usual paths: Anthropic News/Engineering and
DeepLearning.AI's The Batch. These stay out of the MVP; see `FUTURE_SCOPE.md`
(scraping fallback) and §11.

## 5. Workflows, not agents

**Decision: VectorScout uses fixed workflows written in plain Python, and no
open-ended agents. One exception, decided 2026-12-20: concept web research
(Phase 5b) runs as a small LangGraph graph whose nodes are our own functions,
with hard limits on searches and model calls. LangChain's wrappers are not
used anywhere.**

- **Workflow vs agent.** In a workflow the code decides the steps; the AI
  model fills in one step. In an agent the model decides which step comes
  next, calling tools in a loop.
- **Every command has known steps.** `teach` is: look up prerequisites
  (graph) → put them in learning order (NetworkX) → for each concept,
  retrieve context and write one lesson → write the main lesson → recap. The
  same holds for `scan`, `jargon`, `doc` and the rest. Nothing here needs the
  model to choose its own path.
- **Workflows are cheaper and more predictable.** An agent loop spends tokens
  deciding what to do, often repeats lookups, and its cost per command varies.
  A workflow makes a known number of calls, which the cost tiers in §3.13
  rely on.
- **Easier to test.** Each step can be unit-tested with fixed inputs; an
  agent's path changes from run to run.
- **Why no LangChain or LangGraph:**
  - LangGraph is built for long-running agents: state graphs, pausing and
    resuming, human approval steps, many cooperating agents. VectorScout's
    state is a few rows in SQLite and its steps are a Python function.
  - LangChain wraps model calls, retrievers and parsers. Its abstractions
    hide the exact prompt and token count; VectorScout needs both visible to
    control cost and check citations.
  - Both add large dependencies that change often, to replace about a
    hundred lines of our own code.
- **The research graph exception.** Researching a concept has a real
  branch: search, let the model propose links from the results, and search
  once more with a better query if the results were weak. The user chose
  LangGraph for this step. To keep §3.13's cost rules:
  - Nodes call VectorScout's own Tavily adapter and AI client, so every
    prompt, token count and citation check is the same as elsewhere; no
    LangChain chat models, tools or retrievers.
  - The route between nodes is decided by code from the results (how many
    cited, resolvable links came back), not by the model choosing tools.
  - At most 2 searches and 2 model calls per concept, and a recursion
    limit on the graph; the answer is cached for good in `ai_decisions`.
  - No checkpointer: the graph runs in memory inside one command.
  - Dependency: `langgraph` only. Whatever it pulls in (for example
    `langchain-core`) is checked at install and not imported by our code.
- **Where an agent might be worth it later:** `whatif` and `expand`, where
  the next search depends on what the last one found. If evaluation shows a
  fixed workflow misses related work there, add one **bounded** tool-use loop
  (a step limit and a token budget) with the Anthropic SDK directly, still
  without a framework.

## 6. Knowledge graph design

The exact schema, including every table below, lives in `docs/DATABASE.md`,
which is the source of truth when the two differ.

No separate graph database. At VectorScout's scale (thousands to tens of
thousands of concepts) the graph fits comfortably in SQLite, and keeping it
in the same file as the documents and vectors means one transaction updates
everything together.

### 6.1 Nodes

| Table | Holds |
| --- | --- |
| `concepts` | Canonical ID (Wikidata QID or provisional ID), name, short description, Wikipedia URL, status (`canonical` / `provisional`) |
| `aliases` | Every surface form that maps to a concept ("RAG", "retrieval augmented generation", common typos) |
| `documents` | Every source item: type (`paper`, `blog_post`, later `video`), title, URL, ID, date, site or venue, image URL |
| `chunks` | Passages of a document with their embeddings (sqlite-vec) |

### 6.2 Edges

| Table | Holds |
| --- | --- |
| `concept_edges` | `from_concept`, `to_concept`, type (`prerequisite_of`, `subclass_of`, `part_of`, `related_to`), confidence, evidence source |
| `mentions` | Which concept appears in which chunk of which document: the link between the graph and the sources |
| `path_items` | Which documents and concepts belong to which path |
| `paths` | Path name, status (`active` / `archived`), merged-from paths |
| `output_cache` | Cached command results by (command, concept), shared across paths |
| `sessions` | Session name, created and last-active times, last output (for restoring references), status (`active` / `archived`), merged-from sessions |
| `session_paths` | Which sessions are linked to which paths, and whether the link was automatic or manual (many-to-many) |
| `session_entries` | Sequence number, path it ran in, typed line, step, command and arguments, structured output, citations, concepts covered, status, pinned flag, note text, model, tokens, latency, time |

### 6.3 Using the graph

- Simple walks (all prerequisites of a concept, up to a set depth) run in
  SQL with recursive queries.
- Graph algorithms (cycle detection, learning order, layouts for
  `foundation`, `teach` and `doc` diagrams) run in memory on the relevant
  subgraph (plain Python since Phase 5; NetworkX was not needed).
- Links come from structure (Wikidata, Wikipedia: Phase 5) and from one
  batched AI proposal call (Phase 5b), combined; web research only from
  VectorScout's own sources, for concepts the model does not know.
- If the graph outgrows SQLite, or multi-user hosting arrives, the same
  node/edge model moves to a graph database behind the Knowledge API without
  changing the commands.

## 7. Citation contract (applies to every phase)

Every fact the tool shows must be traceable to a source.

- Every paper has an arXiv ID or DOI and a URL (arXiv papers link to their
  abstract page).
- Every blog post has its original URL, site name and publish date.
- Every image in a document has a caption naming its source and a link.
- Every concept has a Wikidata QID or Wikipedia URL, or is marked
  `provisional` with the documents it was found in.
- Every prerequisite link stores where it came from and a confidence value.
  An AI-researched link stores the web pages from the provider's search
  results (grounding metadata), never a URL the model wrote itself.
- Every AI-generated sentence that states a fact carries a citation marker
  `[S1]`, `[S2]`… pointing to a stored source. An answer with uncited claims,
  or a citation pointing to a source that was not retrieved, **fails the
  test suite** and is not shown as is.
- Every command output and PDF ends with its sources. `expand`
  synthesizes instead of listing articles, but still cites.

## 8. Testing standard (applies to every phase)

Each phase is done only when all four kinds of test pass:

| Kind | What it checks |
| --- | --- |
| **Unit tests** | Pure logic: parsing, feed parsing, matching, scoring, graph walks, rendering, storage |
| **API tests** | Every external service and the AI model: recorded responses for repeatable tests, a small live smoke test run on demand (itself rate-limited), and error, 304, 429, timeout and robots handling |
| **Latency tests** | Each command against its budget (§10) |
| **Citation tests** | The contract in §7 |

Tests check behaviour, not internals: a test must fail if the feature is
broken. Recorded responses mean the normal test suite sends **no** requests
to arXiv or any other provider.

## 9. Phases

Phases 0–8 deliver the core navigation experience (find, map, learn, teach).
Phases 9–11 complete the MVP (release 1.0). Phase 12 is the first addition
after it (release 1.1).

### Phase 0: Shell, syntax, help and rendering framework

- Project layout, packaging, config, API key loading (`.env`, never
  committed).
- Banner, tagline, prompt; `exit`; history.
- Guidance (§3.10), free parts: tab completion (commands, paths, sessions,
  addresses; concepts once the graph exists), inline syntax hints, the
  plain-English pattern matcher with confirmation, and the next-step
  suggestion framework that each command plugs into.
- Parser: case, colons, quotes, `>` / `&&` / `;`, addresses `[1.2]`, `[1-3]`,
  `[*]`, failsafe, unknown-command suggestions.
- Rendering framework: answer schemas, style templates, Rich renderers,
  streaming, address and citation styling, Sources footer, plain-text
  fallback.
- `help`, `help <command>`, `help combinators`, `help examples`, generated
  from one command registry so help never goes out of date.
- Token and latency log.

#### Tests

- Unit: every syntax form and chain in §3.7 parses correctly; references and
  `Invalid reference`; every registered command has help text and at least
  one example; renderers on sample replies; plain-text fallback.
- Latency: shell start; `help`.
- Citation: the Sources footer always appears when a command cites.

### Phase 1: Storage, paths and sessions

- SQLite with the tables in §6, plus `paths`, `sources`, the fetch queue,
  usage log.
- `path create`, `path list`, `switch` (picker), `switch <name>`; active path
  remembered.
- Sessions as a separate entity: `session new / open / list / show / rename
  / delete`, automatic date-named session, automatic and manual
  `session link`, `session merge` / `restore`, `path merge` / `restore`,
  `note`, `pin`, `recall` / `recall all`; every later command records
  its entries through one recorder, so no command can skip recording.

#### Tests

- Unit: create, duplicates, missing path, isolation between paths, shared
  concepts visible everywhere; every command and chain step is recorded in
  order; reopening a session restores its references; `#n` ranges; `recall`
  finds entries across sessions; failed commands are marked; a session that
  switches paths records the right path per entry and links to both;
  merging sessions keeps time order and both sets of notes; merging paths
  deduplicates documents and keeps every session link; archived originals
  restore exactly.
- Latency: `switch`, `path list`.
- Citation: the schema rejects documents or concepts without a source.

### Phase 2: Fetch pipeline and `search`

- The pipeline in §4: registry, scheduler, per-host limiter, conditional
  fetching, backoff, adapters, deduplication, enrichment queue.
- arXiv, Semantic Scholar and Hugging Face adapters with their limits.
- `search "<topic>"`: fetch, store, embed, retrieve, one cited summary.

#### Tests

- Unit: limiter never exceeds a host's rate (including across two
  processes); arXiv gap ≥ 3 s with one connection; backoff and
  `Retry-After`; 304 handling; deduplication; ranking.
- API: recorded arXiv, Semantic Scholar and Hugging Face responses; 429,
  503, timeouts.
- Latency: cold and warm `search`.
- Citation: every summary sentence cited; every paper has an ID and URL;
  arXiv links point to abstract pages.

### Phase 3: Concept linking

- Concept dictionary from Wikidata and Wikipedia; dictionary and fuzzy
  matching; domain filter and context similarity; AI only for close calls;
  provisional concepts.

#### Tests

- Unit: hand-labelled tricky cases (same word, different meanings; typos;
  "RAG"; new terms).
- API: recorded Wikidata and Wikipedia responses.
- Latency: linking time per document.
- Citation: every concept has a QID/URL or is provisional with its documents.

### Phase 4: Feeds, `source`, `scan` and `focus`

- RSS, Atom and WordPress adapters; `source add` discovery; `source list` /
  `remove`; the five default sources and presets.
- Signal filtering: merging, `UPDATE: builds on …`, pre-ranking, one batched
  AI call for the shortlist.
- `scan`, `focus <topic>`; `search` includes matching posts.

#### Tests

- Unit: feed parsing (including malformed feeds), discovery on sample
  sites, polling intervals and `max-age`, merging, follow-up detection,
  topic filtering.
- API: recorded responses for each default source; no feed; `robots.txt`
  disallow; 429; the AI batch returns valid JSON for every item.
- Latency: `scan` cold and warm; `source add`.
- Citation: every item has its URL, source and date; no item without a
  stored document.

### Phase 5: Foundation graph

- Prerequisite candidates (Wikidata hierarchy, Wikipedia lead links, RefD,
  citation and date order); scoring; batched AI yes/no checks for uncertain
  links; concept importance per domain.
- *As built:* the evidence for the bundled concepts ships with the app
  (`scripts/build_graph.py`); concepts outside it are built online with two
  requests. Citation order was dropped (no reliable "introducing paper");
  Wikidata dates count against links from newer to older concepts. The
  check asks "A first, B first or neither" on the mid tier. See PROGRESS.md.

#### Tests

- Unit: scoring, cycles, learning order, importance ranking.
- Evaluation: precision and recall against ~40 hand-labelled AI concepts
  (and LectureBank if suitable), each source alone versus combined.
- Latency: cold build and cached lookup.
- Citation: every link has a source and confidence.

### Phase 5b: AI-proposed concept links (hybrid)

Added 2026-12-20 after Phase 5's evaluation, revised the same day after a
literature search (PROGRESS.md log). Structure alone found 13 % of the
hand-labelled prerequisites (45 % with the AI check), and nothing finds a
link that no Wikipedia lead names (positional encoding and softmax before
the transformer). Published work agrees that an LLM asked directly is
competitive with trained prerequisite classifiers (arXiv 2402.14293), and
that adding retrieved text did not reliably help for well-known concepts.

**Decision: a hybrid.** Structure proposes and sets direction (Phase 5),
the model proposes what structure cannot see, and the two are combined.
Web research (Tavily search combined with Gemini, see step 4) is for
concepts the model does not know, and for known concepts only if the
evaluation shows it raises F1.

**Steps (a workflow, on the first `prerequisites` use of a concept):**

1. *Proposal call* (mid tier, no web search, one call a run): for the
   concept and up to 5 of its direct prerequisites not yet proposed, the
   model lists up to 8 concepts a learner must understand first (direct
   ones, most important first, each with a reason) and up to 8 closely
   related concepts (relation: part of, variant of, used with, alternative
   to, applied in). It says `known: false` for a concept it does not
   recognise, and then lists nothing.
2. *Names to concepts* through the dictionary (exact, singular, close
   spelling), no network. Names it cannot place are kept with the cached
   answer, not guessed.
3. *Combine with structure:*
   - AI and structure agree → accepted, marked `ai_proposal`.
   - AI alone → accepted with confidence 0.6, marked `ai_proposal`.
   - AI names the reverse of a structural link → the link is reversed (the
     model decides the direction, as the check would).
   - Structure alone → stays pending and unshown; the check is not asked
     about a concept that has a proposal (measured: it lowered precision
     from 0.70 to 0.43). Concepts without one are checked as in Phase 5.
   - Links already decided by the check or the user are never overruled.
   - Related concepts → `related_to` links, the relation kept as evidence;
     an uncertain prerequisite guess between the two is rejected.
4. *Research graph* (LangGraph, our own nodes; §5): for a concept the
   model does not know (`known: false`, typically very new), and only when
   a Tavily key is set (`key set tavily`, Phase 11):
   - `search`: one Tavily basic search (one credit, 5 results, Wikipedia
     excluded because its lead is fetched separately).
   - `propose`: one mid-tier call with the Wikipedia lead, the search
     results and up to 4 stored papers or posts as numbered evidence, and
     the normal citation rules; an item without a valid citation is dropped.
   - `judge` (code, no model): fewer than 3 cited links that resolve to
     dictionary concepts counts as weak.
   - `refine` (code): a weak first round searches once more with a
     narrower query (the concept plus "prerequisites", or the names that
     did not resolve), then `propose` runs again over both result sets.
   - `combine`: links from both rounds are merged; a link found in both,
     or that also matches the model's own proposal or the structure, gets
     the higher confidence, and the cited page is kept as the source.
   - Without a Tavily key the graph runs only `propose` over the Wikipedia
     lead and stored sources (as built in step 1). With no evidence at all,
     the structural graph stands.
   - Known concepts: the live evaluation compares structure + proposals
     (F1 0.61) against the same plus the research graph on all 50 gold
     concepts (about 50–100 credits). It runs for known concepts only if
     F1 rises. Giving the model the full Wikipedia article lowered F1 to
     0.49 (PROGRESS log), so this is not assumed.
   - **Wikipedia or not (the user's rule, 2026-12-20):** if Tavily + Gemini
     gives higher precision than the Wikipedia-based setup, Wikipedia is
     dropped. The same evaluation (prerequisites and related, 50 gold
     concepts) scores these setups:

     | Setup | Wikipedia used for |
     | --- | --- |
     | A. Structure + proposals (shipped) | links, leads, research lead |
     | B. A + research graph with the Wikipedia lead | the same |
     | C. Structure + proposals + research graph, Tavily only (wikipedia.org not excluded from search) | links and leads, not the research lead |
     | D. Proposals + research graph, Tavily only, no structure | nothing |

     - **C beats B:** research stops fetching the Wikipedia lead.
     - **D beats A, B and C:** structure stops using Wikipedia as well. The
       Wikipedia link and lead evidence leaves the bundled graph, and with
       it the WLM relatedness built on it. A new concept is built from
       Wikidata and the research graph alone.
     - **Kept either way:** Wikidata, which supplies the concept IDs, labels,
       aliases and statements.
     - **The dictionary:** it uses Wikipedia article titles and link counts
       for name resolution and importance. If D wins, the plan is revised
       for those before they are removed; nothing is removed blind.
     - **Recall and F1** are reported next to precision, so the trade-off is
       visible when the rule is applied.
     - **Result (2026-12-20; 109 Tavily searches, 109 mid-tier calls):**

       | Setup | P | R | F1 | Related F1 |
       | --- | --- | --- | --- | --- |
       | A | 0.71 | 0.54 | 0.61 | 0.47 |
       | B | 0.60 | 0.62 | 0.61 | 0.45 |
       | C | 0.59 | 0.62 | 0.60 | 0.44 |
       | D | 0.61 | 0.61 | 0.61 | 0.41 |

       Tavily + Gemini did not give higher precision (C 0.59 against B
       0.60; D 0.61 against A 0.71), so **Wikipedia stays**. Research also
       lowers precision on known concepts for the same F1 when its links
       are simply added. Why: the links research adds beyond the model's
       own proposal are 29 % precise. But links that both name are 93–96 %
       precise, which step 6 uses.
5. *Cache forever*, per concept and template version (`ai_decisions`).
6. *Confirmed view* (decided 2026-12-20, the user's choice of the most
   precise rule; VectorScout_Development_Challenges.md §2.3):
   - A prerequisite is **confirmed** when the model's own proposal and the
     research graph both name it as a foundation. With search off, the
     second source is the structure (Wikidata or Wikipedia) instead. A
     link the user added or kept is confirmed by them.
   - With a Tavily key, research runs for every concept looked at, not only
     unknown ones: the concept first, then its direct prerequisites, at most
     3 concepts a run (each ≤ 2 searches and 2 calls, once), the rest on
     later uses. After a failed search (rate limit, refused key, credits
     used up) the rest of the run does not search.
   - `foundation` and `teach` show **only confirmed links** by default.
     The others are kept and shown, marked *suggested*, only on request
     (`--all`). The default view says how many were left out.
   - Without any AI key nothing can be confirmed: the structure's links are
     shown (as in Phase 5), none marked confirmed.
   - Only an AI note that names the link as a foundation counts as
     support; a "related, not a foundation" note does not (this bug cost 3
     points of precision until fixed).
   - Measured through the store on the gold set: **P 0.95, R 0.32** (all
     links: P 0.60, R 0.62). Concepts the model does not know have no
     proposal, so their researched links stay suggested.
   - False-negative audit of the confirmed view (saved answers): 33 % of
     gold links confirmed; 31 % named as a foundation by one source only;
     22 % named by no source (the model lists 4–5 foundations where the
     gold set has more detail; not an alias problem); 7 % named as related;
     6 % only in the structure; 3 % two hops away. Measured options to raise
     recall: structure as an alternative second source (P 0.92, R 0.39);
     counting "part of" as a foundation changes nothing.
   - A second-stage verifier typing every candidate (784 pairs, 54 calls)
     reached P 0.65–0.72 at R 0.51–0.57, so it does not replace this rule.
     Option, not yet planned: order the `--all` list by it (one-source
     links it calls direct are 0.69 precise; the rest 0.29).

**Not used:** Gemini's Grounding with Google Search. Its terms forbid
storing, analysing or learning from grounded results and building an index
or database from them, and they require Google's Search Suggestions widget
(VectorScout_Development_Challenges.md §2.2). Tavily's terms allow this use.
LectureBank has no stated licence, so it is not bundled.

**Second step: relatedness.** *As built:* the Wikipedia Link-based Measure
(Milne & Witten 2008) over the bundled in-links only ranks: it was weak on its
own (precision 0.13 for each concept's top 5). Structural `related_to` links
are now each concept's 2 closest mutual links by that measure (652 links
instead of 9,047); a concept with a proposal shows the model's related
concepts instead, and structure's unnamed guesses are hidden. Measured
against a related-concepts gold set (39 concepts, 222 links, drafted by
Claude) with the concepts that build on each one: every mutual link P 0.05
R 0.63; structure now P 0.25 R 0.20; with proposals P 0.52 R 0.43.

**Cost:** one mid-tier call (about 1–1.5k tokens in, 1.5k out) per six
concepts, once; a second call only for unknown concepts. Answers are shared
by all paths. Research: at most 2 Tavily credits and 2 calls per researched
concept, once. Without an AI key, the structural graph from Phase 5 is shown.

#### Tests

- Unit: schema limits, name resolution, every combining rule, decided links
  untouched, reinstall keeps AI-proposed links, cache and template version,
  unknown concepts (with and without evidence, uncited items dropped).
- API: recorded proposal replies (Gemini and Claude shapes).
- Evaluation (live, about 10 calls): on the gold set, proposals alone,
  structure + proposals, and + the check; targets precision ≥ 0.6 and
  recall ≥ 0.6 for direct prerequisites. Related concepts in step two.
- Latency: the cached read stays < 50 ms.
- Citation: every link has evidence; researched links cite a source page.
- Research graph: each route (strong first round; weak then refined; no
  key; search error or used-up plan) with recorded Tavily replies; never
  more than 2 searches or 2 calls; the key never appears in a URL or log.
- Usage display (§3.13): token and search counts, `off` states, refreshed
  only after a command.

### Phase 6: `foundation`, `core` and `jargon`

- `foundation` map with numbered branches, animation and drill-down; `core`;
  `jargon` with its three groups.
- `foundation` shows confirmed prerequisites only (Phase 5b step 6), with a
  line such as "3 more suggested: `foundation <topic> --all`"; `--all`
  marks each unconfirmed link *suggested*.
- *As built (2026-12-20; PROGRESS.md):*
  - **One-line meanings at no cost:** Wikidata's description of each concept,
    plus the model's stored reason for each link ("why"). This replaces
    `jargon`'s planned extra AI call.
  - **`core`'s fields:** each key concept shows what it is, what it builds
    on, related ideas and how many of your documents mention it. "Why it
    exists" and "where it is used" come with Phase 7's `learn`.
  - **Drill-down:** map items carry their concept ID, so `foundation > [1.2]`
    follows the concept, not its name.
  - **Progress:** slow steps print a progress line before they start
    ("Asking the model…", "Researching … on the web…").
  - **Known issue:** a concept's first map took 37–59 s live (Gemini mid
    tier, 3–31 s a call), over the 10 s budget. Later reads take
    milliseconds. The fix is open (PROGRESS.md).

#### Tests

- Unit: numbering, drill-down and back, layouts, narrow-terminal fallback,
  `jargon` grouping.
- Latency: first frame, full render.
- Citation: each node and term can show its source.

### Phase 7: Concept commands

- One engine (retrieve → template → one call → validate → render) for
  `isolate`, `learn`, `explain`, `deep`, `working`, `compare`, `ask`.
- `[*]` and ranges with the cost guard; global output cache.
- Plain-English translation with one small-model call when no free pattern
  matches; next-step suggestions for every concept command.

**As built (2026-12-20):**

- Evidence for a known concept is its Wikipedia introduction (fetched once,
  stored in `concept_intros`) plus the library-wide passages that mention it
  most, so the shared cache does not depend on the active path. Plain-text
  subjects and `ask` search the active path; `ask` needs one and is not cached.
- No evidence → a note and a `search` suggestion, no AI call.
- Checks: main prose cites every sentence; steps, sub-ideas, compare rows and
  `ask` details carry at least one marker; examples and analogies may skip
  markers but never cite an unknown source; shape rules per command.
- `--refresh` forces a new answer. Single-concept commands mark the concept
  `learning` in the active path.
- AI translation runs only for requests of three or more words, or questions;
  only translations that bind to a built command are proposed or stored.
- Not built: the cost guard's count of answers already saved; the
  "cited passages support their sentences" check (needs a second model or an
  entailment check; Phase 11); skipping confirmation for often-accepted
  translations; latency test for translation (a model call).

#### Tests

- Unit: each schema's rules (six steps for `working`, one concept for
  `isolate`, four sections for `learn`); chained refinement; cost guard;
  cache hits and refresh.
- Unit (guidance): a hand-written set of plain-English requests maps to the
  expected commands (free patterns and AI translation); invalid
  translations are rejected; nothing runs without confirmation;
  suggestions only contain valid commands and addresses.
- API: recorded AI replies; invalid reply retried once; missing evidence.
- Latency: cached and uncached; plain-English translation.
- Citation: full contract, including a check that cited passages support
  their sentences.

### Phase 8: `teach`

- The teaching workflow in §3.4 and §5: definition → ordered foundations →
  one lesson per foundation, each linked to the main concept → main lesson →
  recap; `continue` / `skip` / `stop`; reuses cached lessons.
- Depth limit (default: direct prerequisites plus one level, at most about
  six lessons), adjustable.

**As built (2026-12-20):**

- `continue`, `skip` and `stop` are commands (`next` is an alias of `continue`); each lesson is a recorded
  session entry. `teach X --direct` teaches only the direct foundations; `--restart` starts over.
- The plan uses the confirmed links `foundation` shows; lessons are one cached mid-tier call each; a skipped
  lesson is never written. A course belongs to its path and survives restarts.
- `continue` saves progress only after the next lesson is written, so a failed call loses nothing.
- Recap: a list in learning order with each lesson's status, not a drawn tree (drawing waits for Phase 9's
  diagrams).
- Not built: `teach X > doc` producing the whole course in one line (`doc session` builds it from the
  recorded lessons, Phase 9); the hand-reviewed evaluation runs (RAG, attention, LoRA) need live model calls and
  wait for the user's OK.

#### Tests

- Unit: lesson order follows the prerequisite order; every foundation lesson
  names how it connects to the main concept; resuming and skipping; cache
  reuse.
- Evaluation: a few hand-reviewed `teach` runs (RAG, attention, LoRA) for
  clarity and correct order.
- Latency: first lesson time; next-lesson time.
- Citation: every lesson cites its sources.

### Phase 9: `doc`

- Every `doc` form in §3.11: line outputs, last output, entry ranges,
  pinned items, whole sessions as study notes (grouped by concept, ordered
  by the prerequisite graph) or as a journal; Typst template per output
  type; contents page; concept-map and timeline images; fetched images with
  captions; bibliography; save and print the path.

**As built (2026-12-20):**

- Every form in §3.11. The title is optional (the document is then named after its content); a new
  document never overwrites an earlier one (`Title (2).pdf`). Each PDF is recorded in `generated_docs`
  (migration 0009).
- The document is written as JSON and laid out by one Typst template (`documents/templates/doc.typ`) with a
  layout per output type: lessons (framed, without the terminal's progress bar and "type continue" lines),
  maps, cards, default. Text is passed as data, never as markup, so nothing in a source can change the
  layout. Only Typst's bundled fonts are used: the same PDF on every machine.
- Study notes: outputs grouped by their subject's concept, groups ordered foundations first with the
  accepted prerequisite links (up to three levels), the later of two identical outputs kept, notes placed with
  the concept they name or else after the output they followed; sections labelled with their path when a
  session spans several. Journal: by day, with the entry number, time and the command typed.
- Diagrams (matplotlib): a concept map per `foundation`, `core`, `jargon` or `teach` output in output
  documents (a `foundation` tree keeps its own shape), one map of everything covered in session and path
  documents (including the concepts those commands listed, so a course has its map), a timeline for dated
  lists. Figures print at their drawn size.
- Images: those published with the cited sources (feed items, Hugging Face papers), fetched through the fetch
  layer (robots.txt, host limits, fetch log), checked and re-encoded as PNG, scaled to at most 1,600 px,
  kept in `documents/.images` so each is fetched once; at most six per document and six seconds of fetching;
  each captioned with its source, a citation and a link. Missing, forbidden or broken images are left out
  and listed in the confirmation.
- One bibliography: sources numbered in reading order, one entry per URL, only what the text cites.
- Not built: figures from arXiv's HTML pages (each paper page costs a 3-second arXiv slot; left for later).

**Review fixes (2026-12-20, after `/code-review`):**

- Study notes across sessions (`doc path`, or a session resumed in another) keep timeline order; entry
  numbers restart in each session, so notes that point at an entry are labelled with its session
  (`<session> #4`) when the document covers more than one.
- `doc` refuses a `[n]` reference (`teach X > doc [1-2]` used to make one identical PDF per item): it
  documents the outputs before it on the line.
- Images: the 5 MB cap is enforced while the body streams (a declared larger length is refused before
  reading); the six-second budget covers the robots.txt fetch, the wait for the host's slot and the download,
  and each image gets only the time left.
- The knowledge store is opened only when the document needs it; if it cannot be opened, the PDF is still
  made (no foundations-first order, links between concepts or images) and the confirmation says so.
- Concept maps wider than ten concepts on a level wrap into extra columns, and every figure is scaled to fit
  both the text width and 8 inches of height.
- Dead code removed across the codebase (unused functions, constants, fields and test-only helpers; see
  PROGRESS.md). `concept_importance` is no longer written (`core` ranks on request in milliseconds); the
  table stays for a later cache. `fetch_log` is now pruned to 30 days when the shell starts.

#### Tests

- Unit: each output type converts to the template; study-notes grouping and
  foundations-first order; journal order; failed entries excluded; notes
  placed with their concept; missing or broken image handled; long
  documents paginate.
- API: recorded image downloads (rate-limited like everything else).
- Latency: PDF build time for a typical `teach` document.
- Citation: every image captioned; bibliography matches the citations.

### Phase 10: Research commands

- `expand`, `archive`, `whatif`, `scan week`.

**As built (2026-12-21):**

- One fixed workflow per command (`workflows/research.py`): fetch, store and index, choose the evidence
  without AI, then one mid-model call whose reply is checked and asked again once if it fails. Answers reuse
  the concept commands' cache (`output_cache`), keyed by the subject and refreshed when the evidence changes;
  a search repeated within 24 hours is answered from the stored results, so a second run sends no request.
- `expand <concept>`: arXiv and Semantic Scholar, posts from followed sources, the concept's Wikipedia
  introduction, the passages that mention it most and the library's best matches (at most two passages per
  source). The answer is one explanation in 3–5 sections, and must cite at least three different sources
  when there are three; a reply that leans on one source is sent back.
- `archive <domain>`: Semantic Scholar's older, widely cited papers on the domain (published at least five
  years ago, cited 100 times or more; one request a day per domain) and the domain's key concepts that
  Wikidata dates and that the stored sources mention. Milestones are shown oldest first whatever order the
  model gave, as a timeline (`doc` draws it), each linked to its concept where one is known
  (`archive > deep > [1]`). A milestone's period must lie within two years of the dates of the sources its
  "why it mattered" cites, or the answer is sent back.
- `whatif <idea>`: the idea's known concepts from the dictionary (no AI), searches for the idea and for up to
  two pairs of its concepts (arXiv must match both concepts of a pair), stored posts naming them, one Tavily
  search when a key is set (one credit), then the library's closest documents. An idea longer than six words,
  or with fewer than two known concepts, is first turned into 2–3 short searches by one small-model call
  (every word must match; remembered for good). If those find fewer than five papers, one more small call
  proposes broader searches; code stops there (at most two small calls and six searches). Sections IDEA, RELATED, STATUS, WHY, WHAT'S NEW, CONCLUSION, and a note
  listing what was searched. "Already exists" or "exists partially" must name the related work; absolute
  claims ("never been done", "first ever", ...) are sent back.
- `scan week`: the week's stories (built as `scan` builds them) grouped into trends by their opening
  paragraphs' vectors (no AI; a story joins a trend only when its cosine to every story already in it is at
  least 0.80, a trend needs two stories, at most five trends); the model describes what is changing per trend, citing only that trend's stories.
  No trend means no call.
- `key` (Phase 11) is now in the catalog as a planned command, so help lists it; it is never recorded in a
  session.
- Live, hand-checked runs (Gemini, 2026-12-21) changed four things: grouped citation markers (`[S1, S5]`,
  `[S2–S4]`) are split before the check; `archive` makes no call with fewer than three dated sources; trends
  use complete linkage at 0.80 (centroid at 0.75 put 34 of 40 stories in one trend); `whatif` plans long
  ideas into short searches with one bounded broader round (the whole idea as one arXiv phrase found
  nothing). `expand` found 14 relevant sources with its fixed searches, so it has no loop.

#### Tests

- Unit: concept splitting (`whatif`), time ordering (`archive`), clustering
  (`scan week`), a single synthesized explanation (`expand`).
- API: recorded responses; empty or contradictory results.
- Latency: each command cold and warm.
- Citation: statuses, periods and syntheses backed by cited sources.

### Phase 11: Evaluation and hardening

- Token and cost report per command; retrieval, linking, prerequisite,
  `scan` ranking and `teach` quality against simple baselines.
- Error handling, offline behaviour, packaging for installation.
- **API keys set from the app, not by editing `.env`:** a command (working
  name `key set gemini`, also `key set claude`, `key remove`, `key status`)
  that asks for the key without echoing it and stores it in the OS keyring
  (the same place future connectors keep credentials); `.env` keys still
  work as an override. When this ships, the development key is removed from
  the repo's `.env`.
- **Web search key:** the same command sets the search provider's key:
  `key set tavily` (env `TAVILY_API_KEY` as the override), `key remove
  tavily`, and `key status` lists it next to the model keys. Without it,
  concept research runs without web search (structure, model knowledge and
  the Wikipedia intro), and `key status` says search is off. Each user
  brings their own Tavily key (free tier: 1,000 searches a month).

**As built so far (2026-12-21), part 1: hardening and keys:**

- `key set|remove|status` with the OS keyring (Windows Credential Manager, macOS Keychain, Secret Service);
  keys are read when the AI and fetch stack is built, not at start-up (a keyring backend takes ~0.5 s to
  load), and take effect at once. The environment and `.env` still win. Also `key set semantic_scholar`.
- A typed line that looks like a key is refused before anything else: never run, recorded, sent to the
  model for translation, echoed, or written to the history file.
- `vectorscout --usage [DAYS]`: calls, tokens and estimated cost per model template from `usage_log`, at
  dated list prices (a report, not a shell command, so the command set stays as planned).
- Offline: every command was run with all requests failing; all explain and none waits long. `scan`, `focus`
  and `scan week` say "you may be offline" once instead of once per source (only when no host answered at
  all; sites answering with HTTP errors are still listed one by one). An unusable data folder is a
  one-line error, not a traceback.
- Packaging: the wheel carries the migrations, bundled data and PDF template; a clean install runs
  (`--version` in 0.24 s). The source archive leaves `.env` out.
- Not yet: quality evaluations against baselines (retrieval, linking, `scan` ranking, `teach`); the
  prerequisite evaluation exists from Phase 5. They need labelled sets (part 2). The development key leaves
  the repo's `.env` once the owner has moved it to the keyring.

#### Tests

- The full suite plus an end-to-end scripted research session.
- The key command never prints or logs the key; status shows only whether a
  key is set and which provider is active, and whether web search is on.

### Phase 12: Command panel (1.1, after the MVP)

Added 2026-12-21 at the owner's request; not part of 1.0.0. Built on `main`
(1.1.0.dev0), after Phase 11 part 2.

- The F1 / Ctrl+/ panel of §3.14 in `shell/panel.py`: a prompt_toolkit
  overlay built from the registry and `commands/examples.py`, with filter,
  scroll, Enter to insert a command's syntax and Esc to close.
- The toolbar hint `F1: commands` on an empty line; a line in `help` and
  `help combinators` naming the key.
- Plain mode, one-shot mode and the plain prompt stay as they are.
- README: the key in "Using the shell".

#### Tests

- The panel's rows equal `help`'s commands, combinators and references
  (same registry, same order); a planned command shows as planned.
- Filtering: typing `doc` keeps `doc` and the rows that mention documents;
  no match shows "No command matches".
- Enter inserts the syntax into an empty line and never runs it; Esc
  restores the typed line unchanged; nothing is recorded, sent or
  counted in `usage_log`.
- Key bindings exist for F1 and Ctrl+_ in the interactive prompt and not
  in plain or one-shot mode.
- Latency: building the panel's rows under 100 ms (`tests/latency`).

## 10. Latency budgets (initial targets, to be measured and adjusted)

| Operation | Target |
| --- | --- |
| Shell start to prompt | < 1 s |
| `help`, `switch`, `path list`, `session` commands, `recall` | < 100 ms |
| Opening the command panel (F1) | < 100 ms |
| `foundation`, `core`, `jargon` (cached) | < 300 ms to first frame |
| `foundation` (new concept) | < 10 s, with progress (the structural graph at once; AI research fills in) |
| Concept commands (cached) | < 200 ms |
| Concept commands (uncached) | < 2 s to first token |
| `teach` | < 3 s to the first lesson; < 2 s between lessons |
| Plain-English input | < 50 ms when a free pattern matches; < 1.5 s with AI translation |
| `search` | < 1 s warm; < 6 s cold (arXiv's 3-second rule can dominate), with results as they arrive |
| `scan` | < 3 s if sources are not due; < 30 s cold, with progress per source |
| `source add` | < 5 s |
| `doc` | < 10 s for a typical `teach` document |
| `expand`, `archive`, `whatif` | < 15 s, with progress |

## 11. Open items

- ~~How the default graph from `scan` relates to user paths (§3.8).~~ Resolved in
  Phase 4: scan items live in the shared library, not in any path; `search`
  links stored posts that name its topic into the active path.
- Anthropic and The Batch have no feed at the usual paths: leave them out,
  or use the scraping fallback after the MVP.
- Exact default depth for `teach` after the first user tests.
- LectureBank as a second evaluation set: no licence found; only usable
  locally, never committed, unless its authors confirm one.
- Phase 12: which keys open the command panel in each common terminal
  (F1 is taken by VS Code's terminal; Ctrl+/ is the fallback), checked
  before the docs name them.
- Phase 5b: whether to precompute proposals for the ~550 bundled concepts
  with the maintainer's key and ship them (about 95 calls).


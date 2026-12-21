# VectorScout

**From foundations to frontier.**

VectorScout is a learning and research companion for artificial intelligence that you use from the command line.
You give it a concept such as "RAG" or "attention", and it can:

- **map** what the concept builds on, so you know what to learn first;
- **teach** it to you lesson by lesson, starting from its foundations;
- **explain** it at the level you want, from very simple to technical;
- **keep you current** with the most important updates from papers and AI blogs;
- **research** a topic: collect papers, show how a field evolved, or check whether an idea already exists;
- **record** everything you do in sessions, and turn your work into PDF documents.

Every answer is built from real sources (Wikipedia, Wikidata, arXiv, Semantic Scholar and the blogs you follow), and
every claim is cited with a link. VectorScout never answers from the AI model's memory alone.

This is the `main` branch (version 1.1.0.dev0), where development continues. The released version is on the
`release/1.0` branch (1.0.0rc1, a release candidate); the install steps below use it.

---

## Contents

1. [Installing VectorScout](#1-installing-vectorscout)
2. [API keys: what they are for and how to set them](#2-api-keys-what-they-are-for-and-how-to-set-them)
3. [Your first ten minutes](#3-your-first-ten-minutes)
4. [Using the shell](#4-using-the-shell)
5. [Core ideas: paths, sessions, numbered items, sources and costs](#5-core-ideas-paths-sessions-numbered-items-sources-and-costs)
6. [Paths: organising your work by topic](#6-paths-organising-your-work-by-topic)
7. [Sessions, notes, pins and recall](#7-sessions-notes-pins-and-recall)
8. [Keeping up: scan, focus and sources](#8-keeping-up-scan-focus-and-sources)
9. [Collecting papers: search](#9-collecting-papers-search)
10. [Concept maps: foundation, core and jargon](#10-concept-maps-foundation-core-and-jargon)
11. [Understanding a concept: isolate, learn, explain, deep, working, compare, ask](#11-understanding-a-concept)
12. [Guided courses: teach, continue, skip, stop](#12-guided-courses-teach-continue-skip-stop)
13. [Research: expand, archive, whatif and scan week](#13-research-expand-archive-whatif-and-scan-week)
14. [Documents: doc](#14-documents-doc)
15. [Combining commands](#15-combining-commands)
16. [Recipes: complete workflows](#16-recipes-complete-workflows)
17. [What it costs and how to keep it low](#17-what-it-costs-and-how-to-keep-it-low)
18. [Working without keys or without internet](#18-working-without-keys-or-without-internet)
19. [Settings and where your data lives](#19-settings-and-where-your-data-lives)
20. [Troubleshooting](#20-troubleshooting)
21. [Command reference](#21-command-reference)
22. [Privacy, data sources and attribution](#22-privacy-data-sources-and-attribution)

---

## 1. Installing VectorScout

### What you need

- **Python 3.12 or newer.**
- **[uv](https://docs.astral.sh/uv/)**, a Python package manager. Install it with the one-line command on its
  website. On Windows:

  ```powershell
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  ```

  On macOS or Linux:

  ```bash
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ```

- **About 300 MB of free disk space**: the program, its libraries, and a small embedding model that is downloaded
  the first time you search.
- An internet connection for anything that fetches sources. Many commands also work offline
  (see [section 18](#18-working-without-keys-or-without-internet)).

Nothing else needs installing: the PDF engine and the local search models come with the package.

### Option A: install it as a command (recommended)

Download or clone the repository, open a terminal in its folder, and run:

```bash
git clone https://github.com/CH-V-SAditya/vectorscout.git
cd vectorscout
git switch release/1.0
uv tool install .
```

Open a **new** terminal and start it from any folder:

```bash
vectorscout
```

Check the version with `vectorscout --version`. It should print `vectorscout 1.0.0rc1`.

- **To update** after pulling a newer version: run `uv tool install . --reinstall` in the repository folder.
- **To uninstall**: run `uv tool uninstall vectorscout`. Your data folder (`~/.vectorscout`) is kept; delete it by
  hand if you want everything gone.

### Option B: run it from the repository without installing

```bash
cd vectorscout
uv sync
uv run vectorscout
```

This always runs the code currently checked out, which is handy if you switch branches.

### Option C: build a wheel and install it with pip

```bash
uv build
pip install dist/vectorscout-1.0.0rc1-py3-none-any.whl
```

### The first start

The first time VectorScout starts, it creates its data folder (`~/.vectorscout`, which is
`C:\Users\<you>\.vectorscout` on Windows) with your database inside. You will see the banner, the tagline and a hint:

```text
Type help for commands, or just ask in plain English.
vectorscout>
```

The commands that read the concept graph install the bundled graph on first use. This is instant and makes no
requests. The first `search` downloads the local embedding model (about 67 MB) once.

---

## 2. API keys: what they are for and how to set them

VectorScout works without any keys, but the AI-written answers need one. There are four keys, and all are optional.

| Key name | What it enables | Without it | Where to get it |
|---|---|---|---|
| `gemini` | All AI-written answers: explanations, lessons, summaries, scan cards, research answers, plain-English commands. Gemini is the default AI provider. | Maps, papers, sources, sessions and documents still work; AI answers are off. | Google AI Studio |
| `claude` | The same as `gemini`, if you choose Claude as the provider (see below). | | Anthropic Console |
| `tavily` | Web search. It checks the AI model's proposed prerequisites against web sources the **first time each concept is mapped** (up to two searches per concept, never again for that concept), and runs one search per `whatif`. The free plan gives 1,000 searches a month. | The model's proposals are checked against Wikidata and Wikipedia instead of the web. | tavily.com |
| `semantic_scholar` | Your own Semantic Scholar rate limit for paper searches, which matters for `archive`. | VectorScout uses Semantic Scholar's shared public pool, which often answers "too many requests". arXiv still works. | Semantic Scholar API |

### Setting a key (recommended way)

Inside VectorScout, type:

```text
key set gemini
```

VectorScout asks for the key and **does not show it as you paste it**. Press Enter. The key is stored in your
operating system's secure keyring:

- **Windows**: Credential Manager
- **macOS**: Keychain
- **Linux**: Secret Service (for example GNOME Keyring or KWallet)

The key is used immediately; you don't need to restart. If the key does not start the way that provider's keys
usually do (for example `AIza…` for Gemini), VectorScout asks you to confirm before storing it.

### Checking and removing keys

```text
key status
```

This shows a table with each key, whether it is **set (keyring)**, **set (environment or .env)** or **not set**, and
what it is used for, followed by notes such as whether AI answers and web search are on. It never shows the keys
themselves. `key` on its own does the same.

```text
key remove tavily
```

This asks for confirmation, then deletes the stored key.

### Other ways to provide keys

You can also set keys as environment variables, or put them in a `.env` file in the folder where you start
VectorScout or in `~/.vectorscout/.env`. The repository includes `.env.example` as a template.

| Key | Environment variable |
|---|---|
| gemini | `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) |
| claude | `ANTHROPIC_API_KEY` |
| tavily | `TAVILY_API_KEY` |
| semantic_scholar | `SEMANTIC_SCHOLAR_API_KEY` |

**A key in the environment or `.env` wins over one stored in the keyring.** `key status` tells you which one is in
use. `key set` also warns you when the environment already sets the same key.

### Using Claude instead of Gemini

Set the environment variable `VECTORSCOUT_AI_PROVIDER=claude`, then run `key set claude` (or sign in with
`ant auth login`). Each provider has two model tiers that VectorScout uses: a small, cheap model and a mid-sized
model.

| Provider | Small model | Mid model |
|---|---|---|
| gemini (default) | gemini-3.5-flash-lite | gemini-3.5-flash |
| claude | claude-haiku-5-5 | claude-sonnet-5-5 |

You can override either tier with `VECTORSCOUT_MODEL_SMALL` and `VECTORSCOUT_MODEL_MID`.

### Key safety

- **Only paste a key when `key set` asks for it.** If you type or paste a line that looks like an API key at the
  normal prompt, VectorScout refuses it. It warns you, and the line is not run, not sent anywhere, and not saved
  in your command history.
- Never type the key on the command line itself (`key set gemini AIza…`). VectorScout refuses that too.
- Keys are never printed, logged or written into documents.

---

## 3. Your first ten minutes

A short tour that shows the main ideas. Lines starting with `vectorscout>` are what you type.

1. **Set your key** (once):

   ```text
   vectorscout> key set gemini
   ```

2. **Create a path** for the topic you are studying. A path is a workspace for one topic.

   ```text
   vectorscout> path create rag
   Created path rag and switched to it.
   ```

3. **Start a named session** so everything you do is recorded under a name you choose:

   ```text
   vectorscout> session new rag-week-1
   Started session rag-week-1. Everything you run is recorded in it.
   ```

   The prompt now shows where you are: `vectorscout [rag / rag-week-1]>`.

4. **See what RAG builds on:**

   ```text
   vectorscout> foundation "RAG"
   ```

   You get a numbered map: `[1] generative artificial intelligence`, `[1.1] artificial intelligence`,
   `[2] large language model`, `[3] information retrieval`, plus a suggested learning order and the sources.

5. **Get a beginner explanation of one prerequisite** by its number:

   ```text
   vectorscout> learn > [2]
   ```

6. **Take a full guided course:**

   ```text
   vectorscout> teach "RAG"
   ```

   Read the lesson, then type `continue` for the next one, `skip` to leave the next one out, or `stop` to pause.

7. **Collect papers** on the topic into your path:

   ```text
   vectorscout> search "retrieval augmented generation"
   ```

8. **See what's new in AI today:**

   ```text
   vectorscout> scan
   ```

9. **Turn your session into study notes:**

   ```text
   vectorscout> doc session "RAG study notes"
   ```

   The PDF is saved in `~/.vectorscout/documents/`.

10. **Leave:** type `exit`. Your session is saved and is still there when you come back.

---

## 4. Using the shell

### Starting VectorScout

| Command | What it does |
|---|---|
| `vectorscout` | Starts the interactive shell. |
| `vectorscout -c "<line>"` | Runs one line and exits, for example `vectorscout -c "help teach"`. Useful in scripts. |
| `vectorscout --plain` | Plain text output: no colours, panels or animation. Combine with `-c` if you like. |
| `vectorscout --usage [DAYS]` | Prints the cost report for the last 30 days (or `DAYS`) and exits. See [section 17](#17-what-it-costs-and-how-to-keep-it-low). |
| `vectorscout --version` | Prints the version. |
| `vectorscout --help` | Lists these options. |

### The prompt

The prompt shows your current path and session:

```text
vectorscout [rag / rag-week-1]>
```

Before you create a path it is simply `vectorscout>`.

### Typing commands

- A command is a word followed by its subject: `learn "attention"`.
- **Put multi-word subjects in double quotes**: `compare "LoRA" vs "QLoRA"`, `focus "computer vision"`. Only double
  quotes group words; single quotes and apostrophes are ordinary characters, so plain-English requests like
  `what's RAG?` work.
- Commands are not case-sensitive.
- **Tab** completes command names, subcommands, and the names of your paths and sessions.
- The **bottom bar** shows the syntax and a one-line description of the command you are typing, and on the right
  the AI tokens used today and Tavily searches used this month.
- **Up and Down arrows** recall earlier lines. History is kept between runs, except lines that look like keys.
- **Ctrl+C** clears the line you are typing. **Ctrl+D** (or `exit`, `quit`) leaves.

### Getting help

| Line | Shows |
|---|---|
| `help` (or `?`) | Every command grouped by purpose, with its syntax, what it does and its cost, then the combinators and the most useful combinations. |
| `help teach` | One command in full: purpose, syntax, what it accepts, cost and examples. Works for every command. |
| `help combinators` | How to chain commands, the reference forms (`[2]`, `[1-3]`, `[*]`, `#4`) and the safety rules. |
| `help examples` | All example combinations, grouped by goal. |

Most outputs end with a **Next:** line suggesting two or three good follow-up commands, such as
`Next: teach "retrieval-augmented generation"  ·  learn > [1]  ·  foundation > [1]`. You can type any of them as
shown.

### Asking in plain English

If you're not sure which command to use, just type what you want:

```text
vectorscout> what do I need to know before learning RAG?
```

VectorScout proposes a command line, for example `foundation "RAG"`, and asks:

```text
Run it? [Y/n, or type a corrected line]
```

Press Enter to run it, `n` to cancel, or type a corrected line. Common phrasings are recognised for free. Anything
else costs one small AI call, and the translation is remembered, so asking the same thing again is free. It never
runs a translated command without asking you first.

---

## 5. Core ideas: paths, sessions, numbered items, sources and costs

### Paths

A **path** is a workspace for one topic, such as "rag" or "quantization". Papers you collect with `search` are
stored in the active path, `ask` answers from the active path's sources, and `teach` remembers which foundations
you have already learned in that path. See [section 6](#6-paths-organising-your-work-by-topic).

### Sessions

A **session** is a recorded timeline of your work. Every command line you run becomes a numbered entry (`#1`, `#2`,
…) in the current session. If you never start one, VectorScout records into a session named after today's date
(for example `2026-12-21`). A session can span several paths. See
[section 7](#7-sessions-notes-pins-and-recall).

### Numbered items and references

Outputs number the things in them: concepts in a map (`[1]`, `[2]`, and sub-items like `[1.2]`), papers in a search,
cards in a scan. You can point the next command at them:

| Form | Means |
|---|---|
| `[2]`, `[1.2]` | One numbered item in the most recent output |
| `[1-3]` | A range of items |
| `[*]` | Every top-level item |
| `#4`, `#3-#7` | Entries in the current session (used by `pin` and `doc`) |
| `[S1]`, `[S2]` | Citations to sources in an answer. You see them; you never type them. |

### Sources and citations

Every output ends with a **Sources** list, with titles and links. Sentences in AI answers carry markers like `[S1]`
that point into that list. VectorScout checks every AI answer: if a sentence cites nothing, or cites a source that
was not provided, the answer is asked for once more and otherwise rejected. When there is no evidence at all, the
command says so instead of guessing, and makes no AI call.

### Costs

Every command shows its cost class in `help`:

| Cost class | Meaning |
|---|---|
| **free** | No AI call. |
| **one small-model call** | One call to the cheap model. |
| **one mid-model call** | One call to the mid-sized model. |
| **fetch + one call** | Fetches sources (rate-limited), then one AI call. |
| **one call per lesson** | `teach`: one call each time a new lesson is shown. |

Answers are **saved**. Asking the same thing again shows the saved answer with no AI call, unless new sources have
arrived since. See [section 17](#17-what-it-costs-and-how-to-keep-it-low).

---

## 6. Paths: organising your work by topic

| Command | What it does |
|---|---|
| `path create <name>` | Creates a path and switches to it. Example: `path create quantization`. |
| `path list` | Lists active paths: the number of documents (collected papers and posts) and sessions in each, and the date it was created. The current path is marked. |
| `path list all` | Also lists archived paths (merged originals). |
| `switch <name>` | Switches to another path: `switch rag`. |
| `switch` | Shows a picker of your paths. |
| `switch > [2]` | Switches to path 2 of the last `path list`. |
| `path merge <a> <b> as <name>` | Combines two paths into a new one with all their documents and sessions. The originals are archived, not deleted. |
| `path restore <name>` | Undoes a merge: give the **merged** path's name. The two originals come back and the merged path is archived. |

Example:

```text
vectorscout> path merge lora qlora as finetuning
Merged lora and qlora into finetuning. The originals are archived; undo with: path restore finetuning
```

Notes:

- An archived path cannot be switched to directly. `path list all` shows it, and `path restore` brings it back.
- Path commands are housekeeping, so they are not recorded as session entries.

---

## 7. Sessions, notes, pins and recall

### Session commands

| Command | What it does |
|---|---|
| `session new <name>` | Starts a new session; everything you run from now on is recorded in it. |
| `session show` | The current session as a numbered timeline: each entry's number, the line you typed, the output's title, its path, the time, and whether it is pinned. |
| `session list` | The sessions linked to the current path, with entry count, last activity and paths. |
| `session list all` | Every session, archived ones included. |
| `session open <name>` | Reopens an earlier session. New entries go into it, and references like `[1]` point to its last output again. |
| `session rename <new-name>` | Renames the current session. |
| `session delete <name>` | Deletes a session and all its entries after asking you. **This cannot be undone.** If it was a merged session, its originals are restored. |
| `session merge <a> <b> as <name>` | Combines two sessions into a new one, with entries in time order. The originals are archived. |
| `session restore <name>` | Undoes a merge: give the merged session's name. |
| `session link <session> <path>` | Makes a session also appear under another path (in its `session list`, `recall` and `doc path`). |
| `session unlink <session> <path>` | Removes that link. |

A session is linked automatically to every path you work in while it is open.

### What is recorded

Every command line you run is recorded as one entry, with all its outputs, including failed steps (marked as
failed). Housekeeping commands are **not** recorded: `help`, `exit`, `key`, `path`, `switch`, `session`, `pin`,
`recall` and `source`. `note` records itself as a note entry. Nothing about your keys is ever recorded.

### Notes

```text
note "retriever quality matters more than model size"
```

This adds your own text as the next entry (`Noted as #5.`). Notes appear in documents next to the concepts they
belong to.

### Pins

```text
pin          pins the last output
pin #4       pins session entry 4
```

Pinned entries are marked in `session show`, and `doc pinned` builds a document from only them and your notes.

### Recall

```text
recall "attention"           entries about attention in the sessions of this path
recall all "attention"       the same across every session
recall "attention" > doc "Everything I learned about attention"
```

Recall finds every entry where you covered a concept, including its other names (for example "RAG" also matches
"retrieval-augmented generation").

---

## 8. Keeping up: scan, focus and sources

### scan

```text
scan
```

Shows **the 3 to 5 most important AI updates** from the sources you follow, as cards. Each card has a headline, a
short summary, why it matters, the source, the date and a link.

How it works:

1. VectorScout checks the sources that are due (each source has its own check interval). If none are due, it sends
   no requests at all.
2. It groups items that report the same news from different sources into one story. A story that continues an
   earlier one is marked **UPDATE: builds on …**.
3. It ranks stories without AI: how many sources cover it, the source's weight, upvotes and recency.
4. One small AI call writes the cards for stories that don't have one yet. Cards are saved with the story, so a
   second `scan` with nothing new makes **no AI call**.

Cost: at most one small-model call.

### focus

```text
focus "agents"
```

Shows recent updates (the last 7 days) about one topic only, including its other names. If fewer items match, it
shows fewer: it never pads with unrelated updates. Cost: at most one small-model call.

### Sources

VectorScout follows these sources by default: arXiv lists (cs.AI, cs.CL, cs.LG), Hugging Face Daily Papers, the
Hugging Face Blog, OpenAI News, Ahead of AI, KDnuggets and MarkTechPost.

| Command | What it does |
|---|---|
| `source list` | Each followed source with its type, when it was last fetched, its status, when it is next checked, and how many items it has given. |
| `source add <url>` | Follows a new blog or feed. Give the site's address or its feed address. VectorScout finds the feed (from the page, the common feed paths, or the WordPress API), checks the site's robots.txt, shows its latest three titles and asks you to confirm. |
| `source remove <name>` | Stops following a source. |

```text
source add https://www.kdnuggets.com
```

A source that fails repeatedly is paused for a while and retried later. If none of your sources can be reached,
`scan` says you may be offline and shows what is already stored.

---

## 9. Collecting papers: search

```text
search "quantization"
```

Builds up the **active path's library** on a topic and gives a short, cited summary.

1. Searches **arXiv** and **Semantic Scholar** in parallel, each within its rate limit. An identical search from
   the last 24 hours is reused without any request.
2. Stores the new papers once (no duplicates), indexes them for keyword and meaning-based search, and links them
   to your path, together with stored blog posts that mention the topic.
3. Recognises the concepts in them.
4. One small AI call writes a summary in which every sentence cites a paper.
5. Lists the papers as numbered items, so you can continue with `> learn > [2]` and so on.

Without an AI key, the papers are still collected and listed, just without the summary. If a provider is down or
rate-limited, VectorScout says so and uses what it already has.

`search` is what fills a path with sources, so run it before `ask`, which answers from the path's sources.

Cost: fetch + one small call.

---

## 10. Concept maps: foundation, core and jargon

These three commands draw on VectorScout's **concept graph**: which concepts are prerequisites of which. The graph
comes from Wikidata and Wikipedia (bundled with the app) and is checked by the AI model where those sources are
unclear.

### foundation: what to learn first

```text
foundation "RAG"
```

```text
Foundations of retrieval-augmented generation

Learning order: artificial intelligence → generative artificial intelligence → large language model →
information retrieval → retrieval-augmented generation

[1] generative artificial intelligence: artificial intelligence model capable of generating content … [S1]
  [1.1] artificial intelligence: field that develops and studies software enabling machines … [S3]
[2] large language model: language model built with very large amounts of texts [S5]
[3] information retrieval: activity of obtaining information resources relevant to an information need … [S7]
```

- The concept is in the centre; `[1]`, `[2]`, … are its direct prerequisites, and `[1.1]`, `[1.2]`, … are the
  prerequisites of those.
- Each line says where the link comes from (Wikidata, the Wikipedia introduction, the AI model or a web source).
- **Learning order** is the order to study them in.
- `foundation "RAG" --all` also shows **suggested** links that only one source names, marked
  "suggested, not confirmed".
- `foundation > [1.2]` drills into one prerequisite of the last map.

**Cost: free once a concept has been mapped.** The bundled graph holds only the links that Wikidata and
Wikipedia support. VectorScout shows a prerequisite as *confirmed* only when two independent sources agree: the AI
model's proposal and a second check. So the **first time** a concept is mapped in your installation (by
`foundation`, `jargon`, `teach` or any command that needs its prerequisites), VectorScout checks it once:

1. **"Asking the model for the foundations of N concepts…"**: one mid-model call proposes the foundations of the
   concept and of up to five of its direct prerequisites. Links that are still uncertain go to the model in batches
   (at most three more calls).
2. **"Researching <concept> on the web…"**: with a Tavily key, each concept is checked against web sources, up to
   three concepts per run, each with at most two web searches and two model calls. The remaining prerequisites
   are checked the next times you use them. Without a Tavily key, the model's proposals are checked against
   Wikidata and Wikipedia instead, and only concepts the model does not know are researched (from their Wikipedia
   introduction and your stored papers).

This first check can take up to about a minute. Every answer is kept for good, so later maps of the same concept
appear at once, need no network, and cost nothing. Without an AI key you see only the links Wikidata and Wikipedia
support, plus a note on how many uncertain links were left out. A concept the dictionary doesn't know is looked up
on Wikidata once.

### core: the key concepts of a field

```text
core "computer vision"
```

Shows the **4 to 6 key concepts** of a domain, each with what it builds on and related ideas. Free.

### jargon: the vocabulary

```text
jargon "RAG"
```

Groups a concept's technical terms with one-line meanings:

- **Must know first**: its prerequisites;
- **Parts of it**: its components;
- **Related**: neighbouring ideas.

Free. Continue with `jargon "RAG" > explain [*]` to have every term explained simply.

---

## 11. Understanding a concept

Seven commands explain a concept, each in a different style. They all work the same way:

1. VectorScout gathers **evidence without AI**: the concept's Wikipedia introduction (fetched once and kept) and
   the stored passages from your papers and posts that mention it most.
2. If the same question was answered before with the same evidence, the **saved answer** is shown with no AI call
   ("Saved answer: no AI call. It refreshes when new sources about this arrive.").
3. Otherwise **one AI call** writes the answer in the command's style. The answer is checked for citations and
   shape, and asked for once more if it fails.
4. If there is no evidence at all, the command says so and makes no call.

| Command | Style | Cost |
|---|---|---|
| `isolate <concept>` | **One idea, clearly**: just the core idea with one or two examples. Nothing else. | small |
| `learn <concept>` | **Beginner-friendly**, in four parts: what it is, how it works, an example, where it is used. | mid |
| `explain <concept>` | **Simplify further**: very simple words and analogies. | small |
| `deep <concept>` | **Technical depth**, built up in three stages: simple, intermediate, advanced. Important sub-ideas are numbered so you can follow up on them (`> isolate > [2.1]`). | mid |
| `working <concept>` | **How it works**, in exactly six short steps: start, next action, processing, decision, execution, result. | mid |
| `compare <A> vs <B>` | **Side by side**: a table of aspects with A and B, plus their shared foundations. | mid |
| `ask "<question>"` | **A free-form question** answered from the active path's sources. Answers to `ask` are not saved, because they depend on your path. | mid |

Examples:

```text
isolate "embeddings"
learn "attention"
explain "backpropagation"
deep "attention" > isolate > [2.1]
working "RAG"
compare "LoRA" vs "QLoRA"
ask "why does RAG reduce hallucinations?"
```

### Getting a fresh answer

Add `--refresh` to `isolate`, `learn`, `explain`, `deep` or `working` to ignore the saved answer and make a new call:

```text
learn "attention" --refresh
```

### Continuing from the last output

After `>`, a concept command without a subject works on the previous output's main subject:

```text
isolate "embeddings" > explain        explain embeddings, simplified further
learn > [2]                           a beginner explanation of item 2 of the last output
```

---

## 12. Guided courses: teach, continue, skip, stop

```text
teach "RAG"
```

`teach` gives you a **course**, one lesson at a time:

1. **Lesson 1, the overview**: what the concept is, a picture of how it works, and the foundations to come.
2. **One lesson per foundation**, in learning order. Each lesson says how this foundation is used in the main
   concept and builds on the lessons before it. The course covers the concept's direct prerequisites plus one more
   level, **at most six foundations**.
3. **The main lesson**: the concept itself, in parts, each naming the foundations it relies on.
4. **A recap**: the course in order, showing what you learned and what you skipped. The recap is free.

After each lesson:

| Type | To |
|---|---|
| `continue` (or `next`) | Mark this lesson **learned** and show the next one. |
| `skip` | Leave out the **next** lesson (no AI call for it) and show the one after. |
| `stop` | Pause the course. Your place is kept, even if you close VectorScout. |

To come back, type `teach "RAG"` or `continue`; the course resumes where you stopped.

Options:

| Option | Effect |
|---|---|
| `teach "RAG" --direct` | Only the direct foundations: a shorter course. |
| `teach "RAG" --restart` | Starts over instead of resuming. |

Things to know:

- Foundations you have already **learned in this path** are left out of new courses, so the courses get shorter as
  you learn.
- The first course on a concept may pause at "Asking the model…" and "Researching … on the web…" while its
  foundations are checked. This happens once per concept (see [section 10](#10-concept-maps-foundation-core-and-jargon)).
- Each lesson is one AI call the first time. Lessons are saved, so a resumed or repeated course replays them for
  free.
- Teach a prerequisite from a map: `foundation "RAG" > teach > [1.2]`.
- Save the whole course as a PDF: `teach "RAG" > doc "RAG course"`.

---

## 13. Research: expand, archive, whatif and scan week

Each research command fetches sources (rate-limited), stores and indexes them, picks the evidence without AI, and
then makes **one mid-model call** whose answer is checked for citations, shape and dates. Searches repeated within
24 hours use the stored results, and an answer for the same evidence is never paid for twice.

### expand: everything about a concept

```text
expand "mixture of experts"
```

Gathers papers from arXiv and Semantic Scholar, posts from your followed sources, and the concept's Wikipedia
introduction, then writes **one combined explanation** that cites at least three different sources when three
exist.

### archive: how a field evolved

```text
archive "NLP"
```

Finds older, widely cited papers on the domain (published at least five years ago and cited 100 times or more)
and the domain's key concepts that Wikidata dates. It then lists **milestones in time order**, each checked to
match the dates of the sources it cites. Continue with `archive "NLP" > deep > [3]`.

`archive` relies on Semantic Scholar. Without a `semantic_scholar` key its shared public pool is often busy; set
the key if `archive` reports "too many requests".

### whatif: does this idea already exist?

```text
whatif "RAG with a prerequisite graph"
```

1. Finds the known concepts in your idea, without AI. A long idea, or one with fewer than two known concepts, is
   first turned into two or three short searches by one small AI call.
2. Searches papers for the idea and for pairs of its concepts. If that finds fewer than five papers, one more small
   call proposes broader searches.
3. Makes one web search if you have a Tavily key.
4. Shows the **related work** (numbered), a **status** with reasons, what the idea adds, and the list of searches
   it ran.

| Status | Meaning |
|---|---|
| **already exists** | A source does the idea. |
| **exists partially** | Sources do a large part of it. |
| **new combination** | Its parts exist separately, but no source combines them. |
| **possibly novel** | Nothing searched comes close. |

The status is deliberately cautious: novelty is relative to what was searched, never absolute.

### scan week: what is changing

```text
scan week
```

Takes the week's stories (built as `scan` builds them), groups them into **trends** without AI, and explains
**what is changing** in each trend, citing only that trend's stories. Continue with `scan week > expand > [1]`.

---

## 14. Documents: doc

`doc` turns your work into a **PDF**. It makes **no AI calls**; it lays out what you already have.

### What to put in the document

| Line | Contents |
|---|---|
| `… > doc "<title>"` | The outputs earlier on the same line (after `>` or `&&`). |
| `doc "<title>"` | The last output. |
| `doc #3-#7 "<title>"` | Session entries 3 to 7. |
| `doc pinned "<title>"` | Pinned entries and your notes. |
| `doc session "<title>"` | The whole current session as **study notes**. |
| `doc session <name> "<title>"` | Another session, by name (archived ones too). |
| `doc session journal "<title>"` | The session as a **dated journal**. |
| `doc path "<title>"` | Every session of the active path, as one set of study notes. |

The title is optional; without one, the document is named after its content.

### Formats

- **Outputs** (for `… > doc`, `doc`, `doc #a-#b`, `doc pinned`): one section per output.
- **Study notes** (for `doc session` and `doc path`): grouped by concept, **foundations first**, duplicates merged,
  and your notes next to the concept they belong to.
- **Journal** (for `doc session journal`): by day, with the commands you typed.

### What is in a document

- A **concept map** diagram for every `foundation`, `core`, `jargon` or `teach` output, or one map of everything
  the session covered.
- A **timeline** for dated lists such as `archive`.
- Up to six **images** published with the cited sources.
- One **bibliography** for the whole document.

Only steps that succeeded are included; failed commands are left out.

### Where documents are saved

In the `documents` folder of your data folder: `~/.vectorscout/documents/<title>.pdf`. VectorScout prints the
full path after saving, along with the number of pages, sections, sources and diagrams.

Examples:

```text
teach "RAG" > doc "RAG course"
learn "RAG" && jargon "RAG" && working "RAG" && doc "RAG notes"
foundation "transformers" > learn [*] > doc "Transformer foundations"
doc session "RAG study notes"
doc session journal "Week 1"
doc #3-#5 "Attention notes"
doc pinned "RAG essentials"
doc path "Everything on RAG"
```

---

## 15. Combining commands

You can join several commands on one line.

| Operator | Name | Meaning | Example |
|---|---|---|---|
| `>` | Refine | Each step works on the previous result; with `[n]` it targets that item. | `scan > deep > [2]` |
| `&&` | And then | Runs the next command only if the previous one succeeded. | `learn "attention" && working "attention"` |
| `;` | Then, regardless | Runs the next command even if the previous one failed. | `scan ; focus "quantization"` |
| `[*]`, `[1-3]` | For each | Runs the command once per numbered item. | `jargon "RAG" > explain [*]` |

### How `>` and references work

- `foundation "RAG" > learn > [2]`: the map, then a beginner explanation of its item 2.
- `jargon "transformers" > deep [1-3]`: deep explanations of terms 1, 2 and 3.
- `isolate "embeddings" > explain`: without a reference, the next step uses the previous output's main subject.
- A reference goes right after a command that has no subject: `learn > [2]`, not `learn "x" > [2]`.
- A reference on its own line works on the most recent output, even one from an earlier line:
  `foundation > [1.2]`.

### Safety rules

- **Failsafe:** if any part of a line is invalid, only the first command runs and the problem is reported. An
  unknown reference prints `Invalid reference` and nothing runs.
- **Cost guard:** running a command on more than five items (`[*]`, `[1-8]`) asks first and shows how many AI calls
  it will make.

---

## 16. Recipes: complete workflows

### Learn a new concept from scratch

```text
path create rag
session new rag-week-1
foundation "RAG"                       see what it builds on
teach "RAG"                            the guided course; continue / skip / stop
jargon "RAG" > explain [*]             make sure every term is clear
working "RAG"                          the mechanics in six steps
doc session "RAG study notes"          a PDF of everything, foundations first
```

### Close a gap in one prerequisite

```text
foundation "RAG" > teach > [1.2]       teach one prerequisite from its own foundations
isolate "embeddings" > explain         the core idea, then simpler
```

### Your daily update

```text
scan                                   the top 3–5 updates
scan > deep > [2]                      a deep dive on update 2
scan > jargon > [1]                    the new terms needed for update 1
focus "agents" > isolate > [1]         agent news, then the core idea of the first
```

### Your weekly review

```text
scan week                              the trends of the week
scan week > expand > [1]               everything about the first trend
doc session journal "Week 51"          the week as a dated journal
```

### Map a field

```text
core "computer vision" > teach > [1]   the key concepts, then a course on the first
archive "NLP" > deep > [3]             how NLP evolved, then depth on milestone 3
core "reinforcement learning" > jargon [*]
compare "LoRA" vs "QLoRA" > jargon
```

### Research an idea

```text
path create my-idea
search "prerequisite graphs for learning"
whatif "RAG with a prerequisite graph"
whatif "RAG with a prerequisite graph" > expand > [2]
ask "how do existing systems order prerequisites?"
doc path "Idea background"
```

---

## 17. What it costs and how to keep it low

VectorScout is built to spend as little as possible on AI calls.

### What is free

`help`, `key`, every `path` and `session` command, `note`, `pin`, `recall`, `source`, `foundation`, `core`, `jargon`
and `doc` make no AI calls. (A first `foundation` on a new concept may check its links once; see
[section 10](#10-concept-maps-foundation-core-and-jargon).)

### What is never paid for twice

- Concept answers, lessons, scan cards and research answers are saved with a fingerprint of their evidence and
  reused until new evidence arrives.
- Searches repeated within 24 hours reuse the stored results.
- Plain-English translations and link checks are remembered for good.
- A skipped lesson is never generated.

### Seeing what you've spent

The **bottom bar** of the shell shows the tokens used today and the Tavily searches used this month, for example
`Gemini 48.2k tok today · Tavily 37/1000 this month`. These are counted on this computer only; a key you also use
elsewhere has used more.

For a full report:

```bash
vectorscout --usage          # the last 30 days
vectorscout --usage 7        # the last week
```

It shows, for each kind of AI call: how many calls, how many were sent back for a retry, tokens and output per
call, time per call, and an **estimated cost** at the providers' list prices (with the date the prices were
checked), plus totals and the Tavily searches. It reads only your local log and asks no provider for anything.

### Tips

- Use `isolate` and `explain` (small model) before `learn` and `deep` (mid model) when a quick idea is enough.
- Use `teach … --direct` for a shorter course.
- Mark foundations learned with `continue`, so later courses skip them.
- Use `[*]` with care: the cost guard asks before running more than five calls.

---

## 18. Working without keys or without internet

| Situation | What still works |
|---|---|
| **No AI key** | Paths, sessions, notes, pins, recall, sources, `foundation`/`core`/`jargon` (links that Wikidata and Wikipedia support), `search` (papers collected and listed, no summary), `scan` (stored items) and `doc`. AI commands say that no key is set and make no call. |
| **No Tavily key** | Everything; the model's proposed prerequisites are checked against Wikidata and Wikipedia instead of the web, and `whatif` skips its web search. |
| **No Semantic Scholar key** | Everything; paper searches may get "too many requests" from Semantic Scholar, and arXiv still answers. `archive` is the most affected. |
| **Offline** | Every free command on stored data: paths, sessions, notes, recall, maps of concepts already stored, saved answers and `doc`. Commands that need the network say the source could not be reached, and `scan` shows what is already stored ("you may be offline"). Nothing crashes, and nothing is lost. |

---

## 19. Settings and where your data lives

### Environment variables

| Variable | What it sets | Default |
|---|---|---|
| `VECTORSCOUT_HOME` | The data folder | `~/.vectorscout` |
| `VECTORSCOUT_AI_PROVIDER` | `gemini` or `claude` | `gemini` |
| `VECTORSCOUT_MODEL_SMALL` | The small model's ID | the provider's default |
| `VECTORSCOUT_MODEL_MID` | The mid model's ID | the provider's default |
| `VECTORSCOUT_CONTACT` | An email address or URL of your choice, sent to Wikimedia so it allows faster lookups (1 a second instead of 10 a minute) | not set: nothing personal is sent |
| `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `ANTHROPIC_API_KEY`, `TAVILY_API_KEY`, `SEMANTIC_SCHOLAR_API_KEY` | Keys (see [section 2](#2-api-keys-what-they-are-for-and-how-to-set-them)) | not set |

These can also go in a `.env` file in the folder where you start VectorScout, or in the data folder.

### The data folder

`~/.vectorscout` (or `VECTORSCOUT_HOME`) contains:

| File or folder | Contents |
|---|---|
| `vectorscout.db` | Your database: paths, sessions, papers, posts, concepts, the concept graph, saved answers and the usage log. |
| `documents/` | The PDFs you make with `doc`. |
| `models/` | The local embedding model (downloaded on first use). |
| `history.txt` | Your command history (lines that look like keys are never saved). |

To back up everything, copy this folder. To start completely fresh, delete it (your keys stay in the OS keyring;
remove them first with `key remove` if you want them gone).

---

## 20. Troubleshooting

| Problem | What to do |
|---|---|
| `vectorscout` is not found after `uv tool install .` | Open a new terminal. If it is still missing, run `uv tool update-shell` and open a new terminal again. |
| "no key: answers are off" | Run `key set gemini` (or the provider you use), then check with `key status`. |
| A key is set in the keyring but isn't used | A key in the environment or `.env` wins. `key status` shows which one is in use. |
| "That line looks like it contains an API key, so it was not run…" | You pasted a key at the prompt. Use `key set <name>` and paste it only when asked. |
| Semantic Scholar says "too many requests" | Set a `semantic_scholar` key, or try again later. arXiv results still appear. |
| `foundation` says "N uncertain links not shown" | Without an AI key only well-supported links are shown. Set a key, or use `--all` to see suggested links (marked). |
| An AI command says it has no evidence | Run `search "<topic>"` first so the path has sources, or check the spelling of the concept. |
| `Invalid reference` | The number doesn't exist in the most recent output. Look at the output again, or rerun the command that produced the list. |
| `scan` shows nothing new | Nothing new has arrived from your sources since the last check. Each source is checked on its own schedule. |
| Wikidata lookups are slow (about 6 seconds each) | Wikimedia limits clients without contact details. Set `VECTORSCOUT_CONTACT` to raise the limit. |
| "VectorScout cannot use its data folder" | Set `VECTORSCOUT_HOME` to a folder you can write to. |
| Colours or the bottom bar look wrong in your terminal | Start with `vectorscout --plain`. In terminals without full console support (for example Git Bash's mintty on Windows) VectorScout switches to a simple prompt automatically. |
| You want to see what you have spent | `vectorscout --usage`. |

---

## 21. Command reference

### Basics

| Command | Syntax | Cost |
|---|---|---|
| help | `help [command \| combinators \| examples]` (alias `?`) | free |
| exit | `exit` (alias `quit`) | free |
| key | `key set <name> \| key remove <name> \| key status`; names: gemini, claude, tavily, semantic_scholar | free |

### Paths

| Command | Syntax | Cost |
|---|---|---|
| path | `path create <name> \| path list [all] \| path merge <a> <b> as <name> \| path restore <name>` | free |
| switch | `switch [path-name]` | free |

### Sessions

| Command | Syntax | Cost |
|---|---|---|
| session | `session new <name> \| open <name> \| list [all] \| show \| rename <new-name> \| delete <name> \| merge <a> <b> as <name> \| link <session> <path> \| unlink <session> <path> \| restore <name>` | free |
| note | `note "<text>"` | free |
| pin | `pin [#n]` | free |
| recall | `recall [all] <concept>` | free |

### Discovery

| Command | Syntax | Cost |
|---|---|---|
| scan | `scan [week]` | one small-model call (`scan week`: one mid-model call) |
| focus | `focus <topic>` | one small-model call |
| search | `search "<topic>"` | fetch + one call |
| source | `source add <url> \| source list \| source remove <name>` | free |

### Maps

| Command | Syntax | Cost |
|---|---|---|
| foundation | `foundation <topic> [--all]` | free |
| core | `core <domain>` | free |
| jargon | `jargon <concept>` | free |

### Concepts

| Command | Syntax | Cost |
|---|---|---|
| isolate | `isolate <concept> [--refresh]` | one small-model call |
| learn | `learn <concept> [--refresh]` | one mid-model call |
| explain | `explain <concept> [--refresh]` | one small-model call |
| deep | `deep <concept> [--refresh]` | one mid-model call |
| working | `working <concept> [--refresh]` | one mid-model call |
| compare | `compare <A> vs <B>` | one mid-model call |
| ask | `ask "<question>"` | one mid-model call |

### Teaching

| Command | Syntax | Cost |
|---|---|---|
| teach | `teach <concept> [--direct] [--restart]` | one call per lesson |
| continue | `continue` (alias `next`) | one call per lesson |
| skip | `skip` | one call per lesson |
| stop | `stop` | free |

### Research

| Command | Syntax | Cost |
|---|---|---|
| expand | `expand <concept>` | fetch + one call |
| archive | `archive <domain>` | fetch + one call |
| whatif | `whatif <idea>` | fetch + one call |

### Output

| Command | Syntax | Cost |
|---|---|---|
| doc | `doc [session [journal] [name] \| pinned \| path \| #a-#b] ["<title>"]` | free |

### Combinators and references

| Form | Meaning |
|---|---|
| `>` | Refine: work on the previous result |
| `&&` | And then, if it succeeded |
| `;` | Then, regardless |
| `[n]`, `[n.m]`, `[a-b]`, `[*]` | Numbered items of the most recent output |
| `#n`, `#a-#b` | Session entries |

---

## 22. Privacy, data sources and attribution

### What leaves your computer

- **To the AI provider** (Google for Gemini, Anthropic for Claude): only the text needed for each answer, meaning
  the question and the source passages chosen as evidence. Your keys go only to their own provider.
- **To Tavily**: when you have set a Tavily key, the search queries that check a concept the first time it is
  mapped, and those of `whatif`.
- **To arXiv, Semantic Scholar, Wikidata, Wikipedia and your followed sites**: ordinary requests for public pages
  and data, rate-limited (arXiv at most one request every 3 seconds, Wikimedia within its published limits).
  VectorScout respects each site's robots.txt.
- **Nothing personal** is sent unless you set `VECTORSCOUT_CONTACT` yourself.
- Your paths, sessions, notes, documents and usage log stay on your computer.

### Where the knowledge comes from

The bundled concept dictionary (`src/vectorscout/knowledge/data/concepts.json.gz`) is built by
`scripts/build_concepts.py` from [Wikidata](https://www.wikidata.org) (CC0) and English Wikipedia redirect titles.
The bundled prerequisite graph evidence (`src/vectorscout/knowledge/data/graph.json.gz`) is built by
`scripts/build_graph.py` from Wikidata statements and the link targets of English Wikipedia articles; no article
text is stored. Paper metadata comes from arXiv and Semantic Scholar; VectorScout links to arXiv abstract pages and
does not redistribute PDFs. Feeds are read only from published RSS/Atom or WordPress endpoints, and every card links
to the original post.

---

## For developers

```bash
uv sync
uv run pytest            # the test suite sends no network requests
uv run ruff check .
```

A live smoke test (real arXiv, Semantic Scholar, the embedding model, and one small call to the configured AI
provider if its key is set) runs only on demand:

```bash
VECTORSCOUT_LIVE=1 uv run pytest tests/api/test_live.py -s
```

### Project documents (on `main` only)

- `PLAN.md`: the plan and its phases, including what comes after 1.0
- `PROGRESS.md`: development status, decisions and the manual test checklist for 1.0.0rc1
- `FUTURE_SCOPE.md`: ideas beyond the plan
- `VectorScout_Development_Challenges.md`: problems met while building VectorScout and how they were solved
- `docs/REPO_STRUCTURE.md`, `docs/API_FLOW.md`, `docs/DATABASE.md`: reference documentation for building VectorScout
- `docs/CASE_STUDY_PREREQUISITES.md`: the case study

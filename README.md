# VectorScout

**From foundations to frontier.**

VectorScout is a Knowledge Navigation System for AI, used from the command
line. It maps what a concept builds on, teaches it from its foundations up,
keeps you current with cited updates from papers and blogs, and records your
learning sessions so they can become documents.

> Status: under development. See `PROGRESS.md` for what works today.

## Install (development)

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run vectorscout
```

To install it as a command instead: `uv tool install .` (or build a wheel
with `uv build` and install it with pip), then run `vectorscout`.

### API keys

AI answers use Gemini by default. Store your key from inside the app, without
editing any file:

```text
key set gemini      # asks for the key without showing it; kept in the OS keyring
key set tavily      # optional: web search for concept research (free: 1,000 a month)
key set semantic_scholar   # optional: your own Semantic Scholar rate limit
key status          # which keys are set (never the keys themselves)
key remove tavily
```

Keys go to the Windows Credential Manager, the macOS Keychain or the Linux
Secret Service. A key in the environment or in `.env` (see `.env.example`)
still works and wins over a stored one. A line that looks like a key is never
run, saved in the history or sent anywhere: paste keys only when `key set`
asks. To use Claude instead, set `VECTORSCOUT_AI_PROVIDER=claude` and run
`key set claude` (or `ant auth login`). Without credentials, `search` still
collects and lists papers. Without a Semantic Scholar key its shared public
pool often answers "too many requests".

### What it costs

```bash
uv run vectorscout --usage      # last 30 days; --usage 7 for a week
```

lists model calls, tokens and an estimated cost per command from the local
usage log (list prices, checked on the date the report shows; nothing is
asked of the providers).

The first `search` downloads the local embedding model once (about 67 MB).

Concepts in stored papers are recognised offline from a bundled dictionary;
a search topic the dictionary does not know is looked up on Wikidata.
Wikimedia allows clients without contact details only 10 requests a minute,
so VectorScout waits 6 seconds between them. Setting `VECTORSCOUT_CONTACT` to
an email address or URL of your choice raises the limit (one request a
second). Nothing personal is sent unless you set it.

`scan` checks the followed feeds (arXiv lists, Hugging Face daily papers and
blogs, OpenAI News, Ahead of AI, KDnuggets, MarkTechPost), groups items that
report the same news, and shows 3–5 cited cards from one small AI call; a
second `scan` with nothing new sends no requests and makes no AI call.
`focus "<topic>"` shows the last week's items about one topic.
`source add <site or feed URL>` finds a site's feed, checks its robots.txt and
follows it after you confirm; `source list` and `source remove` manage them.

One line without the interactive shell:

```bash
uv run vectorscout -c "help teach"
```

## Run the tests

```bash
uv run pytest
uv run ruff check .
```

The normal run sends no network requests. A live smoke test (real arXiv,
Semantic Scholar, embedding model, and one small call to the configured AI
provider if its key is set) runs only on demand:

```bash
VECTORSCOUT_LIVE=1 uv run pytest tests/api/test_live.py -s
```

## Data and attribution

The bundled concept dictionary (`src/vectorscout/knowledge/data/concepts.json.gz`)
is built by `scripts/build_concepts.py` from [Wikidata](https://www.wikidata.org)
(CC0) and English Wikipedia redirect titles. The bundled prerequisite graph
evidence (`src/vectorscout/knowledge/data/graph.json.gz`) is built by
`scripts/build_graph.py` from Wikidata statements and the link targets of
English Wikipedia articles; no article text is stored. Paper metadata comes from arXiv
and Semantic Scholar; VectorScout links to arXiv abstract pages and does not
redistribute PDFs. Feeds are read only from published RSS/Atom or WordPress
endpoints, robots.txt is respected, and every card links to the original post.

## Documents

- `PLAN.md`: the MVP plan and phases
- `FUTURE_SCOPE.md`: what comes after the MVP
- `PROGRESS.md`: development status
- `docs/REPO_STRUCTURE.md`, `docs/API_FLOW.md`, `docs/DATABASE.md`: reference
  documentation for building VectorScout

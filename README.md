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

AI summaries use Gemini by default: put a Gemini API key (from Google AI
Studio) in `.env` as `GEMINI_API_KEY` (see `.env.example`). To use Claude
instead, set `VECTORSCOUT_AI_PROVIDER=claude` and run `ant auth login` (or set
`ANTHROPIC_API_KEY`). Without credentials, `search` still collects and lists
papers. An optional free
`SEMANTIC_SCHOLAR_API_KEY` raises Semantic Scholar's limit; without one,
its shared public pool often answers "too many requests".

The first `search` downloads the local embedding model once (about 67 MB).

Concepts in stored papers are recognised offline from a bundled dictionary;
a search topic the dictionary does not know is looked up on Wikidata.
Wikimedia allows clients without contact details only 10 requests a minute,
so VectorScout waits 6 seconds between them. Setting `VECTORSCOUT_CONTACT` to
an email address or URL of your choice raises the limit (one request a
second). Nothing personal is sent unless you set it.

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
(CC0) and English Wikipedia redirect titles. Paper metadata comes from arXiv
and Semantic Scholar; VectorScout links to arXiv abstract pages and does not
redistribute PDFs.

## Documents

- `PLAN.md`: the MVP plan and phases
- `FUTURE_SCOPE.md`: what comes after the MVP
- `PROGRESS.md`: development status
- `docs/REPO_STRUCTURE.md`, `docs/API_FLOW.md`, `docs/DATABASE.md`: reference
  documentation for building VectorScout

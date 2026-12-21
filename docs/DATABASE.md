# VectorScout — Database

VectorScout stores everything in **one SQLite file**: documents, chunks and
their vectors, concepts and the knowledge graph, paths, sessions, the fetch
queue, caches and the usage log. One file means one transaction can update
documents, vectors and graph together, so they never drift out of sync.

This document is the source of truth for the schema. `PLAN.md` §6 gives the
overview; the exact tables, columns and rules are here. The code that runs
SQL lives only in `src/vectorscout/storage/` (see `docs/REPO_STRUCTURE.md`).

## 1. File, connection and settings

| Item | Value |
| --- | --- |
| File | `<home>/vectorscout.db` (home: `VECTORSCOUT_HOME` or `~/.vectorscout`) |
| Driver | Python's built-in `sqlite3` |
| Extensions | **sqlite-vec** (vector search), loaded at connection time; **FTS5** (built into SQLite) for keyword search |
| `PRAGMA journal_mode` | `WAL`: readers never block the writer; two open shells can work at once |
| `PRAGMA foreign_keys` | `ON` (SQLite has it off by default) |
| `PRAGMA busy_timeout` | `5000` ms: wait instead of failing when another shell is writing |
| `PRAGMA synchronous` | `NORMAL`: safe with WAL, faster than `FULL` |
| Times | `TEXT` in ISO-8601 UTC (`2026-12-19T10:15:00.000Z`), except the rate limiter, which uses `INTEGER` Unix milliseconds for precision |
| JSON | `TEXT` holding JSON, checked with `CHECK (json_valid(col))` |
| Booleans | `INTEGER` 0/1 with a `CHECK` |

Default time expression used below:

```sql
-- written as NOW in this document
strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
```

## 2. Migrations

- Migrations are numbered SQL files in `storage/migrations/`, applied in
  order at startup by `storage/migrate.py`.
- Each runs in one transaction. Applied migrations are recorded in
  `schema_migrations` with a checksum; a changed checksum on an applied
  migration stops startup with an error (migrations are never edited after
  they ship; fix forward with a new migration).
- `PRAGMA user_version` mirrors the highest applied number for quick checks.
- Before applying a migration to an existing database, `migrate.py` copies
  the file to `vectorscout.db.bak-<version>` so the user can roll back. The
  copy is taken before anything changes, including the `schema_migrations`
  ledger, using SQLite's backup API (safe with WAL).
- Checksums are SHA-256 of the file with line endings normalized to `\n`, so
  a Git checkout with CRLF does not look like an edit.

```sql
CREATE TABLE schema_migrations (
    version     INTEGER PRIMARY KEY,
    name        TEXT    NOT NULL,
    checksum    TEXT    NOT NULL,
    applied_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
```

| Migration | Phase | Tables |
| --- | --- | --- |
| `0001_core.sql` | 1 | `app_state`, `paths`, `path_merges`, `sessions`, `session_merges`, `session_paths`, `session_entries`, `entry_steps`, `usage_log` |
| `0002_documents.sql` | 2 | `sources`, `host_limits`, `fetch_log`, `documents`, `document_identifiers`, `path_documents`, `chunks`, `chunks_fts`, `chunk_vectors`, `searches`, `search_hits` |
| `0003_concepts.sql` | 3 | `concepts`, `aliases`, `mentions`, `ai_decisions` |
| `0004_stories.sql` | 4 | `stories`, `story_documents` |
| `0005_graph.sql` | 5 | `concept_edges`, `edge_evidence`, `graph_builds`, `concept_importance`, `path_concepts`, `entry_concepts` |
| `0006_ai_proposals.sql` | 5b | rebuilds `concept_edges`, `edge_evidence`, `ai_decisions` with new allowed values (§7, §9.1) |
| `0007_cache.sql` | 7 | `output_cache`, `nl_translations`, `concept_intros` |
| `0008_teach.sql` | 8 | `teach_runs` |
| `0009_docs.sql` | 9 | `generated_docs` |
| `0010_query_plans.sql` | 10 | rebuilds `ai_decisions` to allow `query_plan` (§9.1) |

Phase 0 creates only `usage_log` (with exactly the definition below, using
`CREATE TABLE IF NOT EXISTS`); `0001_core.sql` adopts it unchanged.

## 3. Entity overview

```text
paths ──< path_documents >── documents ──< chunks ──< mentions >── concepts
  │                              │            ├── chunks_fts            │
  │                              │            └── chunk_vectors         ├──< aliases
  │                              ├──< document_identifiers              ├──< concept_edges >── concepts
  │                              └── sources (followed feeds)           │        └──< edge_evidence
  ├──< path_concepts >──────────────────────────────────────────────────┤
  │                                                                     └──< concept_importance
sessions ──< session_paths >── paths
  └──< session_entries ──< entry_steps ──< entry_concepts >── concepts

output_cache, ai_decisions, nl_translations: caches
host_limits, fetch_log: fetch pipeline state
usage_log: tokens and latency
```

## 4. Workspace: app state, paths and sessions (0001, Phase 1)

### 4.1 `app_state`

Small key-value store for shell state that survives restarts.

```sql
CREATE TABLE app_state (
    key    TEXT PRIMARY KEY,           -- 'active_path_id', 'active_session_id', 'suggestions_enabled'
    value  TEXT NOT NULL
);
```

### 4.2 `paths`

```sql
CREATE TABLE paths (
    id           INTEGER PRIMARY KEY,
    name         TEXT    NOT NULL COLLATE NOCASE,
    status       TEXT    NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    created_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    archived_at  TEXT,
    merged_into  INTEGER REFERENCES paths(id),
    CHECK ((status = 'archived') = (archived_at IS NOT NULL))
);
-- Names are unique among active paths; an archived path may share a name.
CREATE UNIQUE INDEX paths_active_name ON paths(name) WHERE status = 'active';
```

```sql
CREATE TABLE path_merges (
    merged_path_id  INTEGER NOT NULL REFERENCES paths(id),
    source_path_id  INTEGER NOT NULL REFERENCES paths(id),
    merged_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (merged_path_id, source_path_id),
    CHECK (merged_path_id <> source_path_id)
);
```

**`path merge a b as c`** (one transaction):

1. Archive `a` and `b` first, so `c` may reuse one of their names.
2. Insert path `c`.
3. Copy `path_documents` of `a` and `b` into `c`, one row per document
   (`GROUP BY document_id`), with `added_by = 'merge'`. *(Phase 2.)*
4. Copy `path_concepts`, keeping the most advanced status per concept
   (`learned` > `learning` > `unknown`). *(Added with the table in Phase 5.)*
5. Copy `session_paths` links of `a` and `b` to `c`; a session linked to both
   keeps `manual` if either link was manual.
6. Set `merged_into = c` on `a` and `b`; insert two `path_merges` rows.

**`path restore c`** reverses it: re-activates the sources listed in
`path_merges` and archives `c`. Nothing is deleted (the `path_merges` rows
stay as history), so restore is exact. Restore fails cleanly if another
active path has since taken an original's name. If `c` was the active path,
the first original becomes active.

### 4.3 `sessions`

Sessions are independent of paths; links live in `session_paths`.

```sql
CREATE TABLE sessions (
    id                INTEGER PRIMARY KEY,
    name              TEXT    NOT NULL COLLATE NOCASE,
    status            TEXT    NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    created_at        TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    last_active_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    archived_at       TEXT,
    merged_into       INTEGER REFERENCES sessions(id),
    last_output_json  TEXT CHECK (last_output_json IS NULL OR json_valid(last_output_json)),
    CHECK ((status = 'archived') = (archived_at IS NOT NULL))
);
CREATE UNIQUE INDEX sessions_active_name ON sessions(name) WHERE status = 'active';

CREATE TABLE session_merges (
    merged_session_id  INTEGER NOT NULL REFERENCES sessions(id),
    source_session_id  INTEGER NOT NULL REFERENCES sessions(id),
    merged_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (merged_session_id, source_session_id)
);

CREATE TABLE session_paths (
    session_id  INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    path_id     INTEGER NOT NULL REFERENCES paths(id),
    link_kind   TEXT    NOT NULL CHECK (link_kind IN ('auto', 'manual')),
    linked_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (session_id, path_id)
);
CREATE INDEX session_paths_by_path ON session_paths(path_id);
```

`last_output_json` holds the serialized last `Output`, so `session open`
restores references like `[1.2]`.

### 4.4 `session_entries` and `entry_steps`

One **entry** per typed line (or note); one **step** per command that ran in
it. Entry numbers (`#n`) are what the user sees.

```sql
CREATE TABLE session_entries (
    id           INTEGER PRIMARY KEY,
    session_id   INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    seq          INTEGER NOT NULL,                 -- #n, starts at 1 per session
    kind         TEXT    NOT NULL CHECK (kind IN ('command', 'note')),
    typed_text   TEXT    NOT NULL,                 -- exactly what the user typed
    line_text    TEXT,                             -- the command line that ran (differs after plain-English translation)
    path_id      INTEGER REFERENCES paths(id),     -- active path when the line started
    status       TEXT    NOT NULL CHECK (status IN ('ok', 'partial', 'failed', 'cancelled')),
    pinned       INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1)),
    original_ref TEXT,                             -- "work-week-1#4" when copied in by a session merge
    created_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (session_id, seq)
);

CREATE TABLE entry_steps (
    id            INTEGER PRIMARY KEY,
    entry_id      INTEGER NOT NULL REFERENCES session_entries(id) ON DELETE CASCADE,
    step_index    INTEGER NOT NULL,                -- order within the line, from 0
    group_index   INTEGER NOT NULL,                -- which && / ; group
    command       TEXT    NOT NULL,
    args_json     TEXT    NOT NULL CHECK (json_valid(args_json)),
    target        TEXT,                            -- "[1.2]" when a reference was used
    path_id       INTEGER REFERENCES paths(id),    -- path active when this step ran
    status        TEXT    NOT NULL CHECK (status IN ('ok', 'failed', 'skipped', 'withheld')),
    message       TEXT,                            -- error or skip reason
    output_json   TEXT CHECK (output_json IS NULL OR json_valid(output_json)),
    model         TEXT,
    input_tokens  INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    latency_ms    INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (entry_id, step_index)
);
CREATE INDEX entry_steps_by_command ON entry_steps(command);
```

- A `note` entry has `kind = 'note'`, the note text in `typed_text` and no
  steps.
- `withheld` means the output broke the citation contract and was not shown.
- Documents (`doc`) use only steps with `status = 'ok'`.

**`session merge a b as c`:** archive `a` and `b`; create `c`; copy entries
of `a` and `b` ordered by `created_at` (then `id`, the insertion order),
renumbering `seq` from 1 and storing the old reference in `original_ref`
(`a#4`; an entry already merged keeps its first reference); copy their steps
and `pinned` flags; union `session_paths` (manual wins); take
`last_output_json` from the more recently active original and `created_at`
from the older; set `merged_into = c`. **`session restore c`** re-activates
`a` and `b` and archives `c`.

**`session delete c`** is the only hard delete: entries, steps and links
cascade; `usage_log.session_id` is set to NULL. Deleting a merged session
first restores its originals, so no data is lost by accident.

**Recording rules** (which lines become entries, when sessions are linked to
paths) are in `docs/API_FLOW.md` §3.5.

### 4.5 `usage_log` (created in Phase 0)

```sql
CREATE TABLE IF NOT EXISTS usage_log (
    id                 INTEGER PRIMARY KEY,
    created_at         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    session_id         INTEGER,             -- no FK in Phase 0; sessions arrive in Phase 1
    command            TEXT    NOT NULL,
    status             TEXT    NOT NULL,
    model              TEXT,
    input_tokens       INTEGER NOT NULL DEFAULT 0,
    output_tokens      INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens  INTEGER NOT NULL DEFAULT 0,
    latency_ms         INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS usage_log_by_time ON usage_log(created_at);
```

One row per executed step (and per internal AI call, with `command` set to
the internal purpose, for example `linking.close_call`). Phase 11 builds the
cost report from it (`vectorscout --usage`, `report.py`). API keys are never
stored in the database: they live in the OS keyring (Phase 11) or the
environment. Since Phase 5b each Tavily search is a row too
(`command = 'search_web'`, `model = 'tavily-basic'`, no tokens): the shell's
usage display counts searches this month from it, because `fetch_log` is
pruned after 30 days.

## 5. Sources and the fetch pipeline (0002, Phase 2)

### 5.1 `sources`: followed feeds and APIs

```sql
CREATE TABLE sources (
    id               INTEGER PRIMARY KEY,
    name             TEXT    NOT NULL UNIQUE COLLATE NOCASE,  -- 'MarkTechPost'
    kind             TEXT    NOT NULL CHECK (kind IN (
                         'rss', 'atom', 'wordpress', 'arxiv_rss', 'hf_daily_papers')),
    url              TEXT    NOT NULL UNIQUE,                 -- feed or API endpoint
    site_url         TEXT,                                    -- human-facing home page
    host             TEXT    NOT NULL,
    poll_interval_s  INTEGER NOT NULL CHECK (poll_interval_s >= 3600),  -- 1-hour floor
    next_poll_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    etag             TEXT,
    last_modified    TEXT,
    last_polled_at   TEXT,
    last_status      INTEGER,                                 -- HTTP status of the last poll
    failure_count    INTEGER NOT NULL DEFAULT 0,
    state            TEXT    NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'paused', 'removed')),
    is_default       INTEGER NOT NULL DEFAULT 0 CHECK (is_default IN (0, 1)),
    added_at         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX sources_due ON sources(next_poll_at) WHERE state = 'active';
```

Search-style APIs (arXiv API queries, Semantic Scholar, Wikidata, Wikipedia)
are not rows here; they are called on demand but still go through
`host_limits`. The five default blogs, the three arXiv RSS feeds (`cs.AI`,
`cs.LG`, `cs.CL`, daily) and Hugging Face Daily Papers (every 6 hours) are
inserted by the migration with `is_default = 1` (PLAN.md §4.4).

Phase 4 adds `weight` (how much the source counts when `scan` ranks
stories: OpenAI News 1.5, Hugging Face Daily Papers 1.3, Hugging Face Blog and
Ahead of AI 1.2, MarkTechPost 1.0, KDnuggets 0.8, the arXiv lists 0.6, new
sources 1.0). `source remove` sets `state = 'removed'` and keeps the
documents; `source add` with the same URL follows it again. After a poll, `next_poll_at` = now + the largest of the source's
interval, the response's `Cache-Control: max-age` and one hour. After a
failure it is 1, 2, 4… hours (capped at the interval and 6 hours), or the
host's backoff; five failures in a row set `state = 'paused'`.

### 5.2 `host_limits`: the persisted rate limiter

`host` is a **limit key**, not always a host name: every arXiv host
(`export.arxiv.org`, `rss.arxiv.org`, `arxiv.org`) shares the key
`arxiv.org`, because arXiv counts all requests together. The migration
inserts `arxiv.org` (3000 ms), `api.semanticscholar.org` (3000 ms; the app
lowers it to 1000 ms when a Semantic Scholar key is configured) and
`huggingface.co` (1000 ms). Other hosts get a row with 1000 ms on first use.

```sql
CREATE TABLE host_limits (
    host              TEXT    PRIMARY KEY,            -- limit key: 'arxiv.org', 'api.semanticscholar.org'
    min_interval_ms   INTEGER NOT NULL,               -- 3000 for arXiv
    next_allowed_ms   INTEGER NOT NULL DEFAULT 0,     -- Unix ms when the next request may start
    in_flight         INTEGER NOT NULL DEFAULT 0 CHECK (in_flight IN (0, 1)),  -- one connection per host
    in_flight_since   INTEGER,                        -- to recover from a crashed process
    backoff_level     INTEGER NOT NULL DEFAULT 0,     -- 0 = none; 1,2,3... = 1,2,4... minutes
    backoff_until_ms  INTEGER NOT NULL DEFAULT 0,
    crawl_delay_ms    INTEGER                          -- from robots.txt, if any
);
```

**Reserving a request slot** (atomic across shells and processes):

```sql
BEGIN IMMEDIATE;                      -- takes the write lock
SELECT min_interval_ms, next_allowed_ms, in_flight, in_flight_since, backoff_until_ms, crawl_delay_ms
FROM host_limits WHERE host = :host;
-- in Python: if in_flight and in_flight_since older than 60 s, treat it as stale.
-- If now < max(next_allowed_ms, backoff_until_ms) or in_flight: COMMIT and wait.
UPDATE host_limits
SET in_flight = 1, in_flight_since = :now,
    next_allowed_ms = :now + max(min_interval_ms, coalesce(crawl_delay_ms, 0))
WHERE host = :host;
COMMIT;
-- ... request ...
-- Release: the next request may start one full interval after this one ENDED,
-- so a slow response never shortens the gap.
UPDATE host_limits
SET in_flight = 0, in_flight_since = NULL,
    next_allowed_ms = max(next_allowed_ms, :now + max(min_interval_ms, coalesce(crawl_delay_ms, 0)))
WHERE host = :host;
```

On `429`/`503`: set `backoff_level = backoff_level + 1` and
`backoff_until_ms = now + Retry-After` (or `2^(level-1)` minutes plus up to
15 s of jitter, up to 6 hours). During a backoff the host is not asked at
all: the caller reports it and uses stored data. On success:
`backoff_level = 0`. Each thread of the fetch pipeline uses its own
connection for these updates, so two hosts are fetched in parallel.

### 5.3 `fetch_log`

```sql
CREATE TABLE fetch_log (
    id           INTEGER PRIMARY KEY,
    host         TEXT    NOT NULL,
    url          TEXT    NOT NULL,
    status       INTEGER,                 -- NULL when the request failed before a response
    error        TEXT,
    bytes        INTEGER NOT NULL DEFAULT 0,
    not_modified INTEGER NOT NULL DEFAULT 0 CHECK (not_modified IN (0, 1)),
    started_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    duration_ms  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX fetch_log_by_host_time ON fetch_log(host, started_at);
```

Kept for 30 days (pruned each time the shell builds its service stack); used by tests ("no host exceeded
its rate") and by `source list` (last result per source).

## 6. Documents, chunks and search (0002, Phase 2)

### 6.1 `documents`

Every source item: papers, blog posts, later videos and connector items.

```sql
CREATE TABLE documents (
    id             INTEGER PRIMARY KEY,
    kind           TEXT    NOT NULL CHECK (kind IN ('paper', 'blog_post', 'video', 'note')),
    title          TEXT    NOT NULL CHECK (length(trim(title)) > 0),
    url            TEXT    NOT NULL UNIQUE,          -- canonical URL; arXiv → https://arxiv.org/abs/<id>
    source_id      INTEGER REFERENCES sources(id),   -- feed it came from, if any
    publisher      TEXT,                             -- 'arXiv', 'MarkTechPost', ...
    authors_json   TEXT    NOT NULL DEFAULT '[]' CHECK (json_valid(authors_json)),
    published_at   TEXT,
    fetched_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    abstract       TEXT,                             -- abstract or feed summary
    body_text      TEXT,                             -- cleaned text when available (posts; papers only on demand)
    content_hash   TEXT    NOT NULL,                 -- sha256 of normalized title + abstract/body
    image_url      TEXT,
    tags_json      TEXT    NOT NULL DEFAULT '[]' CHECK (json_valid(tags_json)),
    story_id       INTEGER,                          -- unused: story_documents holds membership (P4)
    CHECK (length(url) > 0),                         -- citation contract: no document without a source
    CHECK (url LIKE 'https://%' OR url LIKE 'http://%')
);
CREATE INDEX documents_by_published ON documents(published_at);
CREATE INDEX documents_by_source ON documents(source_id, published_at);
CREATE INDEX documents_by_hash ON documents(content_hash);
```

```sql
CREATE TABLE document_identifiers (
    document_id  INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    scheme       TEXT    NOT NULL CHECK (scheme IN ('arxiv', 'doi', 's2', 'hf', 'guid', 'wp')),
    value        TEXT    NOT NULL,
    PRIMARY KEY (scheme, value)
);
CREATE INDEX document_identifiers_by_doc ON document_identifiers(document_id);
```

**Deduplication order** when storing a fetched item: (1) any identifier
already in `document_identifiers` → same document; (2) same canonical URL;
(3) same `content_hash`. Otherwise insert. All in one transaction with its
chunks, vectors and identifiers.

### 6.2 `path_documents`

```sql
CREATE TABLE path_documents (
    path_id      INTEGER NOT NULL REFERENCES paths(id),
    document_id  INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    added_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    added_by     TEXT    NOT NULL,     -- 'search', 'scan', 'focus', 'expand', 'archive', 'whatif', 'merge'
    PRIMARY KEY (path_id, document_id)
);
CREATE INDEX path_documents_by_doc ON path_documents(document_id);
```

Documents are stored once and shared; a path *sees* only the documents
linked here. `scan` items are stored once and linked to the active path
only when the user works with them (for example `scan > deep > [2]`).

### 6.3 `chunks`, `chunks_fts`, `chunk_vectors`

```sql
CREATE TABLE chunks (
    id           INTEGER PRIMARY KEY,
    document_id  INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    seq          INTEGER NOT NULL,
    text         TEXT    NOT NULL,
    char_start   INTEGER NOT NULL,
    char_end     INTEGER NOT NULL,
    token_count  INTEGER NOT NULL,
    UNIQUE (document_id, seq)
);

-- Keyword search (BM25), kept in sync with chunks by triggers.
CREATE VIRTUAL TABLE chunks_fts USING fts5(
    text, content='chunks', content_rowid='id', tokenize='porter unicode61'
);
CREATE TRIGGER chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.id, old.text);
    DELETE FROM chunk_vectors WHERE chunk_id = old.id;   -- vectors go with their chunk
END;

-- Vector search (sqlite-vec). 384 dimensions = bge-small-en-v1.5.
CREATE VIRTUAL TABLE chunk_vectors USING vec0(
    chunk_id INTEGER PRIMARY KEY,
    embedding FLOAT[384] distance_metric=cosine
);
```

- Abstracts are one chunk. Blog bodies and full papers (fetched on demand)
  are split into ~350-token chunks with 50-token overlap (tokens estimated
  as 1.3 per word). The first chunk starts with the title, so titles are
  searchable; `char_start`/`char_end` point into the body text.
- Only new documents are embedded, in one batch, before the write
  transaction. If the model cannot be loaded, chunks are stored without
  vectors and retrieval uses keywords only.
- The embedding model is recorded in `app_state` (`embedding_model`); if it
  ever changes, a migration re-embeds all chunks.

**Hybrid retrieval** (`knowledge/retrieval.py`): top 30 by BM25 and top 30
by vector distance, both limited to the active path's documents, merged
with reciprocal rank fusion; the best 8–12 chunks go into the prompt.

The keyword query is built from the search text: each term quoted, joined
with `OR` (common words dropped), so user input can never be FTS syntax.
After fusion, each document's best chunk comes before any second chunk.

```sql
-- keyword half, limited to the active path
SELECT c.id, bm25(chunks_fts) AS score
FROM chunks_fts
JOIN chunks c ON c.id = chunks_fts.rowid
JOIN path_documents pd ON pd.document_id = c.document_id AND pd.path_id = :path_id
WHERE chunks_fts MATCH :query
ORDER BY score LIMIT 30;

-- vector half: k nearest overall (sqlite-vec needs the KNN in its own query),
-- then filtered to the path
WITH knn AS (SELECT chunk_id, distance FROM chunk_vectors WHERE embedding MATCH :query_vector AND k = 200)
SELECT c.id, c.document_id, c.text, knn.distance
FROM knn
JOIN chunks c ON c.id = knn.chunk_id
JOIN path_documents pd ON pd.document_id = c.document_id AND pd.path_id = :path_id
ORDER BY knn.distance LIMIT 30;
```

### 6.4 `searches` and `search_hits`: the 24-hour search memo

An identical query (normalized: whitespace collapsed, lower case) is not sent
to a provider again within 24 hours (docs/API_FLOW.md §5). The memo keeps
which documents each search returned, so the same search in another path
links them without a request. A provider that failed is not recorded, so it
is asked again next time.

```sql
CREATE TABLE searches (
    id            INTEGER PRIMARY KEY,
    provider      TEXT    NOT NULL CHECK (provider IN ('arxiv', 'semantic_scholar')),
    query_key     TEXT    NOT NULL,
    searched_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    result_count  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX searches_by_key ON searches(query_key, provider, searched_at);

CREATE TABLE search_hits (
    search_id    INTEGER NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
    rank         INTEGER NOT NULL,
    document_id  INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    PRIMARY KEY (search_id, rank)
);
```

*Phase 10:* `expand` and `whatif` use the same memo with their queries; `archive` stores its filtered
Semantic Scholar search under the key `archive <year> <domain>` (provider `semantic_scholar`), so the
filters need no new column and a new year asks again.

## 7. Concepts and linking (0003, Phase 3)

The full migration, as built:

```sql
CREATE TABLE concepts (
    id             TEXT    PRIMARY KEY,   -- Wikidata QID 'Q123' or provisional 'vs:<slug>'
    label          TEXT    NOT NULL CHECK (length(trim(label)) > 0),
    description    TEXT,
    wikidata_url   TEXT,
    wikipedia_url  TEXT,
    status         TEXT    NOT NULL CHECK (status IN ('canonical', 'provisional', 'merged')),
    merged_into    TEXT    REFERENCES concepts(id),
    in_ai_domain   INTEGER NOT NULL DEFAULT 1 CHECK (in_ai_domain IN (0, 1)),
    origin         TEXT    NOT NULL CHECK (origin IN ('seed', 'lookup', 'acronym', 'topic', 'user')),
    created_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    -- citation contract: canonical concepts need a reference; provisional ones
    -- are backed by mentions (checked in code: at least one mention).
    CHECK (status <> 'canonical' OR wikidata_url IS NOT NULL OR wikipedia_url IS NOT NULL),
    CHECK ((status = 'merged') = (merged_into IS NOT NULL)),
    CHECK ((status = 'provisional') = (id LIKE 'vs:%') OR status = 'merged'),
    CHECK (wikidata_url IS NULL OR wikidata_url LIKE 'https://www.wikidata.org/wiki/Q%'),
    CHECK (wikipedia_url IS NULL OR wikipedia_url LIKE 'https://en.wikipedia.org/wiki/%')
);

CREATE TABLE aliases (
    alias_norm   TEXT NOT NULL CHECK (length(alias_norm) > 0),  -- lower-case, punctuation and extra spaces removed
    concept_id   TEXT NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    alias        TEXT NOT NULL,     -- as displayed (and as matched, for case-sensitive acronyms)
    origin       TEXT NOT NULL CHECK (origin IN ('label', 'wikidata_alias', 'wikipedia_redirect', 'typo',
                                                 'user', 'extracted')),
    PRIMARY KEY (alias_norm, concept_id)
);
CREATE INDEX aliases_by_concept ON aliases(concept_id);

CREATE TABLE mentions (
    chunk_id    INTEGER NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    concept_id  TEXT    NOT NULL REFERENCES concepts(id),
    surface     TEXT    NOT NULL,          -- text as it appeared
    char_start  INTEGER NOT NULL,          -- offset in the chunk text
    method      TEXT    NOT NULL CHECK (method IN ('dictionary', 'fuzzy', 'context', 'ai')),
    confidence  REAL    NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    PRIMARY KEY (chunk_id, char_start, concept_id)
);
CREATE INDEX mentions_by_concept ON mentions(concept_id);

-- Close-call disambiguations, prerequisite checks and concept-link proposals are asked once and remembered.
-- 'concept_links' added in 0006 (Phase 5b): key = sha256 of "concept|template|version".
-- 'query_plan' added in 0010 (Phase 10): `whatif`'s short searches for a long idea, {"queries": [...]};
-- key = sha256 of the normalized idea, or of "broader|" + it for the one broader round.
CREATE TABLE ai_decisions (
    kind         TEXT NOT NULL CHECK (kind IN ('disambiguation', 'prerequisite_check', 'concept_extraction',
                                               'concept_links', 'query_plan')),
    key_hash     TEXT NOT NULL,           -- sha256 of the normalized question
    result_json  TEXT NOT NULL CHECK (json_valid(result_json)),
    model        TEXT NOT NULL,
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (kind, key_hash)
);

-- Concept embeddings (label + description), made only for concepts that need a context check.
CREATE TABLE concept_vectors (
    concept_id  TEXT PRIMARY KEY REFERENCES concepts(id) ON DELETE CASCADE,
    model       TEXT NOT NULL,
    vector      BLOB NOT NULL
);

-- Online lookups of a name (Wikidata), remembered so a name is looked up once.
CREATE TABLE concept_lookups (
    query_key    TEXT PRIMARY KEY,         -- normalized name
    concept_id   TEXT REFERENCES concepts(id) ON DELETE SET NULL,   -- NULL: nothing suitable found
    looked_up_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- Which chunks the linker has read; chunks stored before Phase 3 are linked on first use.
ALTER TABLE chunks ADD COLUMN linked_at TEXT;
CREATE INDEX chunks_unlinked ON chunks(document_id) WHERE linked_at IS NULL;

-- Wikimedia (2026): 10 requests/min for clients without contact details in the user agent.
-- With VECTORSCOUT_CONTACT set, the app lowers this to one per second (200/min allowed).
INSERT INTO host_limits (host, min_interval_ms) VALUES
    ('www.wikidata.org', 6000),
    ('en.wikipedia.org', 6000);
```

Notes:

- Concepts are **shared by all paths** (PLAN.md §3.8). IDs are Wikidata QIDs;
  provisional concepts (named in papers but not, or not yet, in Wikidata) get
  `vs:<slug>` and are deleted when no mention backs them any more.
- `origin` records how a concept arrived: the bundled `seed` dictionary
  (`knowledge/data/concepts.json.gz`, Wikidata CC0 plus Wikipedia redirect
  titles), an online `lookup`, an `acronym` definition in a paper
  ("Long Form (LF)"), a search `topic`, or the `user`.
- Merging a provisional concept into a canonical one moves its mentions and
  aliases, then sets `status = 'merged'` and `merged_into`; reads follow the
  merge.
- One surface form can map to several concepts ("CNN": convolutional or
  cellular neural network); `mentions.method` says how the choice was made
  (`dictionary`, `context` = embedding similarity with a clear margin, `ai` =
  a batched small-model close call cached in `ai_decisions`).
- `concept_vectors` holds 384-dimension float32 vectors (bge-small), made
  lazily for concepts that share a name.
- `concept_lookups` remembers each online lookup; a miss is retried after 30
  days.
- `chunks.linked_at` marks chunks the linker has read; `save_mentions`
  replaces a chunk's mentions and sets it in one transaction.
- The dictionary is rebuilt when `(alias count, max alias rowid, merged
  count)` changes.

## 8. Feeds and stories (0004, Phase 4)

The full migration, as built:

```sql
-- How much a source counts when ranking (lab news and curated papers above the raw arXiv lists).
ALTER TABLE sources ADD COLUMN weight REAL NOT NULL DEFAULT 1.0 CHECK (weight > 0);
UPDATE sources SET weight = 1.5 WHERE name = 'OpenAI News';
UPDATE sources SET weight = 1.3 WHERE name = 'Hugging Face Daily Papers';
UPDATE sources SET weight = 1.2 WHERE name IN ('Hugging Face Blog', 'Ahead of AI');
UPDATE sources SET weight = 0.8 WHERE name = 'KDnuggets';
UPDATE sources SET weight = 0.6 WHERE kind = 'arxiv_rss';

-- Every source that carried a document: the same paper in arXiv's list and
-- Hugging Face Daily Papers is one document with two sources.
CREATE TABLE document_sources (
    document_id    INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    source_id      INTEGER NOT NULL REFERENCES sources(id),
    first_seen_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    upvotes        INTEGER CHECK (upvotes IS NULL OR upvotes >= 0),   -- Hugging Face Daily Papers
    PRIMARY KEY (document_id, source_id)
);
CREATE INDEX document_sources_by_source ON document_sources(source_id, first_seen_at);
INSERT INTO document_sources (document_id, source_id, first_seen_at)
    SELECT id, source_id, fetched_at FROM documents WHERE source_id IS NOT NULL;

-- The same news from several sources is one story; its AI card is written once.
CREATE TABLE stories (
    id                  INTEGER PRIMARY KEY,
    title               TEXT NOT NULL CHECK (length(trim(title)) > 0),
    first_seen_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    lead_document_id    INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,  -- strongest source
    follows_story_id    INTEGER REFERENCES stories(id) ON DELETE SET NULL,            -- "UPDATE: builds on ..."
    category            TEXT CHECK (category IN ('Models', 'Research', 'Tools', 'Industry', 'Infrastructure')),
    relevance           TEXT CHECK (relevance IN ('Low', 'Medium', 'High')),
    summary_json        TEXT CHECK (summary_json IS NULL OR json_valid(summary_json)),
    summary_model       TEXT,
    shown_at            TEXT,             -- last time scan or focus showed it
    CHECK ((summary_json IS NULL) = (summary_model IS NULL))
);
CREATE INDEX stories_by_first_seen ON stories(first_seen_at);

CREATE TABLE story_documents (
    story_id     INTEGER NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
    document_id  INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    PRIMARY KEY (story_id, document_id)
);
CREATE UNIQUE INDEX story_documents_one_story ON story_documents(document_id);

CREATE INDEX documents_by_fetched ON documents(fetched_at);

-- robots.txt per host, checked at most once a day (RFC 9309).
CREATE TABLE robots_rules (
    host        TEXT    PRIMARY KEY,
    status      INTEGER,                 -- HTTP status; 4xx = no rules, 5xx or NULL = unreachable
    body        TEXT    NOT NULL DEFAULT '',
    checked_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
```

Notes:

- **Feed items are stored keyword-indexed only.** Their chunks get vectors on
  first use: an item considered for a story gets its opening chunk embedded
  (enough to compare stories), and a document linked to a path gets all of its
  chunks embedded (path retrieval needs them). Local embedding runs at about
  20 chunks a second on a laptop CPU, and arXiv's daily lists bring hundreds of
  papers.
- `document_sources` replaces the single `documents.source_id` for counting:
  the same paper in arXiv's list and Hugging Face Daily Papers is one document
  with two rows here, and stories count distinct sources. `documents.source_id`
  still records the first source; `documents.story_id` is unused
  (`story_documents` holds the link, one story per document).
- A document is **recent** if published in the window, or, for a paper, if a
  curated source (not an arXiv list) first carried it in the window: Hugging
  Face often picks a paper days after arXiv announced it.
- Stories are written once: `summary_json` holds the card (`headline`, `why`,
  up to five `details`), with `category`, `relevance` and `summary_model`.
- **Pruning:** papers that only arXiv's daily lists carried, older than 30
  days, in no path, story or search result, are deleted at each `scan`
  (`search` can fetch them again). This keeps the database near the size in
  §13.
- `robots_rules` follows RFC 9309: a 4xx answer means no rules, 5xx or no
  answer means the site is not fetched this time. A `Crawl-delay` is copied
  to `host_limits.crawl_delay_ms`, which the limiter already honours.

## 9. Knowledge graph (0005, Phase 5; 0006, Phase 5b)

### 9.1 `concept_edges` and `edge_evidence`

```sql
CREATE TABLE concept_edges (
    id            INTEGER PRIMARY KEY,
    from_concept  TEXT NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    to_concept    TEXT NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    type          TEXT NOT NULL CHECK (type IN ('prerequisite_of', 'subclass_of', 'part_of', 'related_to')),
    confidence    REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    status        TEXT NOT NULL CHECK (status IN ('accepted', 'pending', 'rejected')),
    verified_by   TEXT CHECK (verified_by IN ('structure', 'ai_check', 'ai_proposal', 'user')),
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (from_concept, to_concept, type),
    CHECK (from_concept <> to_concept),
    CHECK ((status = 'pending') = (verified_by IS NULL))
);
CREATE INDEX concept_edges_to ON concept_edges(to_concept, type, status);
CREATE INDEX concept_edges_from ON concept_edges(from_concept, type, status);

CREATE TABLE edge_evidence (
    edge_id    INTEGER NOT NULL REFERENCES concept_edges(id) ON DELETE CASCADE,
    kind       TEXT    NOT NULL CHECK (kind IN (
                   'wikidata_subclass', 'wikidata_instance', 'wikidata_part_of', 'wikidata_based_on',
                   'wikidata_uses', 'wikidata_facet', 'wikipedia_lead_link', 'wikipedia_link', 'refd',
                   'date_order', 'ai_check', 'ai_proposal', 'ai_research')),
    detail     TEXT    NOT NULL CHECK (length(detail) > 0),  -- the statement, RefD score, years, AI answer
    weight     REAL    NOT NULL,                             -- negative: evidence against
    source_url TEXT    NOT NULL CHECK (source_url LIKE 'https://%' OR source_url LIKE 'ai:%'),
    PRIMARY KEY (edge_id, kind, detail)
);
```

- `A prerequisite_of B` reads "A must be understood before B".
  `subclass_of` and `part_of` run from the narrower concept to the broader
  one; `related_to` is stored once per pair (lower ID first). From structure,
  `related_to` holds each concept's 2 closest mutually linked concepts by
  link overlap (Wikipedia Link-based Measure); a new scoring rule
  (`SCORING_VERSION`) reinstalls the graph like a new bundle.
- **States.** `accepted` links are shown. `pending` links are uncertain
  (they wait for one batched AI check on first use). `rejected` links are
  kept so the same question is never asked twice. Accepted links that would
  close a cycle are made pending.
- **Upgrades.** A newer bundled graph replaces the links made from
  structure; links decided by the AI or the user stay, and so do links of
  concepts built online.
- **AI proposals (Phase 5b).** `verified_by = 'ai_proposal'` marks a link the
  model named in a `links` proposal (evidence `ai_proposal`, source
  `ai:<model>`) or found in sources for a concept it did not know (evidence
  `ai_research`, source the page it cited). A proposal may settle a
  structural guess (accept, reverse or reject it) but never a link the check
  or the user decided. 0006 rebuilds the two tables (and `ai_decisions`)
  because SQLite cannot change a CHECK constraint in place; ids, rows and
  cascades are kept.
- Removed from the plan: the `citation_order` evidence kind (there is no
  reliable "paper that introduced this concept" to compare); Wikidata's
  invention dates (`date_order`) take its place as evidence against links
  that point from a newer concept to an older one.

**All prerequisites of a concept, in SQL** (used by `foundation`):

```sql
WITH RECURSIVE reach(id, depth) AS (
    SELECT :concept_id, 0
    UNION
    SELECT e.from_concept, r.depth + 1
    FROM concept_edges e JOIN reach r ON e.to_concept = r.id
    WHERE e.type = 'prerequisite_of' AND e.status = 'accepted' AND r.depth < :max_depth
)
SELECT * FROM concept_edges
WHERE type = 'prerequisite_of' AND status = 'accepted'
  AND to_concept IN (SELECT id FROM reach WHERE depth < :max_depth);
```

Learning order, cycle removal and redundant links are computed in Python
(`knowledge/graph/order.py`; a subgraph has tens of nodes, so NetworkX is
not needed).

### 9.2 `graph_builds`

```sql
CREATE TABLE graph_builds (
    concept_id   TEXT PRIMARY KEY REFERENCES concepts(id) ON DELETE CASCADE,
    status       TEXT NOT NULL CHECK (status IN ('building', 'built', 'failed')),
    built_at     TEXT,
    depth        INTEGER NOT NULL,
    ai_checks    INTEGER NOT NULL DEFAULT 0
);
```

Concepts outside the bundled graph whose links were built online (two
Wikimedia requests). A failed build is not retried automatically. The
bundled graph itself is tracked by `app_state.graph_bundle_version`.

### 9.3 `concept_importance` (for `core`)

```sql
CREATE TABLE concept_importance (
    domain_id    TEXT NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,   -- e.g. computer vision
    concept_id   TEXT NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    score        REAL NOT NULL,
    doc_count    INTEGER NOT NULL,
    source_count INTEGER NOT NULL,
    computed_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (domain_id, concept_id)
);
```

Recomputed on request (no AI, milliseconds): members are the concepts under
the domain in the hierarchy and the concepts its article links to; the score
mixes how many members build on a concept, how often stored documents
mention it, and whether the domain's lead names it.

*As built:* the ranking is computed on request and not written here (it takes milliseconds and would go
stale as documents arrive); the table is kept, empty, for a later cache.

### 9.4 Learning progress: `path_concepts` and `entry_concepts`

```sql
CREATE TABLE path_concepts (
    path_id     INTEGER NOT NULL REFERENCES paths(id) ON DELETE CASCADE,
    concept_id  TEXT    NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    status      TEXT    NOT NULL DEFAULT 'unknown' CHECK (status IN ('unknown', 'learning', 'learned')),
    first_seen  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (path_id, concept_id)
);

CREATE TABLE entry_concepts (
    step_id     INTEGER NOT NULL REFERENCES entry_steps(id) ON DELETE CASCADE,
    concept_id  TEXT    NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    role        TEXT    NOT NULL CHECK (role IN ('subject', 'covered', 'mentioned')),
    PRIMARY KEY (step_id, concept_id)
);
CREATE INDEX entry_concepts_by_concept ON entry_concepts(concept_id);
```

`recall <concept>` is a join from `entry_concepts` to `entry_steps`,
`session_entries` and `session_paths` (filtered to the active path, or not
for `recall all`). `learn`, `teach` and `explain` move a concept to
`learning`; finishing its `teach` lesson moves it to `learned`. Both tables
are created in 0005 and first written in Phases 6–8.

## 10. Caches (0007, Phase 7)

### 10.1 `output_cache`

```sql
CREATE TABLE output_cache (
    command           TEXT NOT NULL,          -- 'learn', 'isolate', 'teach.lesson', ...
    subject_key       TEXT NOT NULL,          -- concept ID, or normalized text when unlinked
    template_version  INTEGER NOT NULL,       -- bump to invalidate after a template change
    output_json       TEXT NOT NULL CHECK (json_valid(output_json)),
    source_fingerprint TEXT NOT NULL,         -- hash of the evidence: chunk IDs, and the intro's URL + text hash
    model             TEXT NOT NULL,
    created_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    hits              INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (command, subject_key, template_version)
);
```

**Shared across paths.** For a known concept the evidence is its Wikipedia
introduction plus the library-wide passages that mention it most, so it does
not depend on the active path. A cached entry is refreshed when that evidence
changes (`source_fingerprint` differs), meaning new sources about the concept
arrived; `--refresh` forces a new answer. `compare` uses the key
`<A key>|<B key>`; `ask` is never cached. Phase 10 adds `expand` and `archive` (keyed by the concept, or
the text), `whatif` (the normalized idea) and `scan.week` (one row, key `week`, refreshed when the week's
trend stories change).

### 10.2 `nl_translations`

```sql
CREATE TABLE nl_translations (
    text_norm       TEXT PRIMARY KEY,
    command_line    TEXT NOT NULL,
    origin          TEXT NOT NULL CHECK (origin IN ('pattern', 'ai')),
    accepted_count  INTEGER NOT NULL DEFAULT 0,
    last_used_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
```

Repeated plain-English requests reuse the stored translation (no AI call).
Only translations that parse and bind to a built command are stored. Every
translation is still shown for confirmation; skipping it after several
acceptances is not built (Phase 11 at the earliest).

### 10.3 `concept_intros`

```sql
CREATE TABLE concept_intros (
    concept_id  TEXT    PRIMARY KEY REFERENCES concepts(id) ON DELETE CASCADE,
    url         TEXT    NOT NULL CHECK (url LIKE 'https://%'),
    title       TEXT    NOT NULL,
    text        TEXT    NOT NULL,
    fetched_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
```

A concept's Wikipedia introduction, fetched once (one Wikimedia request) the
first time a concept command needs it, and cited as `<title> (Wikipedia)`.

### 10.4 Learning progress

Concept commands (`isolate`, `learn`, `explain`, `deep`, `working`) set the
concept to `learning` in the active path's `path_concepts` (0001). The status
never goes down: `unknown` < `learning` < `learned`.

## 11. Teaching and documents (0008–0009, Phases 8–9)

A course belongs to the **path** it was started in (the plan had `session_id`): sessions change every day, and
`teach X` or `continue` should resume a course on another day in the same path. `stopped` is used when
`--restart` replaces a course; `stop` itself only pauses (the run stays `in_progress`). Lessons are not stored
here but in `output_cache` (`teach.intro` and `teach.main` keyed by the concept, `teach.lesson` by
`<foundation>|<concept>`), so replaying a course costs nothing.

```sql
CREATE TABLE teach_runs (                -- as built in 0008
    id             INTEGER PRIMARY KEY,
    path_id        INTEGER REFERENCES paths(id) ON DELETE CASCADE,   -- NULL: no active path
    concept_id     TEXT    NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    plan_json      TEXT    NOT NULL CHECK (json_valid(plan_json)),   -- [{"kind", "concept_id", "skipped"}]
    current_index  INTEGER NOT NULL DEFAULT 0 CHECK (current_index >= 0),   -- the lesson shown last
    status         TEXT    NOT NULL DEFAULT 'in_progress'
                   CHECK (status IN ('in_progress', 'completed', 'stopped')),
    started_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX teach_runs_active ON teach_runs (path_id, status, updated_at);

CREATE TABLE generated_docs (           -- as built in 0009
    id           INTEGER PRIMARY KEY,
    title        TEXT NOT NULL,
    file_path    TEXT NOT NULL,
    scope        TEXT NOT NULL,          -- 'line', 'last', 'entries:#3-#7', 'pinned', 'session:<id>', 'path:<id>'
    format       TEXT NOT NULL CHECK (format IN ('study_notes', 'journal', 'outputs')),
    session_id   INTEGER REFERENCES sessions(id) ON DELETE SET NULL,   -- the session it came from, if one
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX generated_docs_session ON generated_docs (session_id);
```

The PDF itself lives in the documents folder (`~/.vectorscout/documents/`); the row records what was made
and from which scope. Images from sources are kept as PNG files in `documents/.images/`, named by a hash of
their URL, so each is fetched once; they are never stored in the database.

## 12. Data rules

1. **Citation contract in the schema:** documents need a URL; canonical
   concepts need a Wikidata or Wikipedia link; every graph edge's evidence
   needs a `source_url`. Code checks the remaining rules (provisional
   concepts need at least one mention).
2. **One transaction per logical change.** Storing a document (row,
   identifiers, chunks, FTS, vectors, path link) is all-or-nothing; so are
   merges.
3. **Archive, don't delete,** for user-facing entities (paths, sessions).
   `session delete` is the only hard delete, after confirmation.
4. **Shared vs per-path data:** `concepts`, `aliases`, `concept_edges`,
   `output_cache`, `ai_decisions` and `documents` are shared; what a path sees
   is defined by `path_documents` and `path_concepts`.
5. **No secrets in the database.** API keys stay in `.env`; connector
   credentials (future) go in the OS keyring.
6. **Retention:** `fetch_log` 30 days; `usage_log` and sessions kept until the
   user deletes them.

## 13. Expected size

| Table | Rough size after a year of daily use |
| --- | --- |
| `documents` | 20,000–50,000 (mostly feed items and abstracts) |
| `chunks` + vectors | 50,000–150,000 (about 0.6 KB of floats each) |
| `concepts` | 5,000–20,000 |
| `concept_edges` | 20,000–80,000 |
| `session_entries` | thousands |

A database of a few hundred MB at most: well within SQLite's comfort zone.
If it outgrows it, PLAN.md §6.3 describes the move.

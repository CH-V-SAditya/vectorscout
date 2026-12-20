-- 0002: sources, the fetch pipeline state, documents, chunks and search (Phase 2).
-- Source of truth: docs/DATABASE.md sections 5 and 6. Needs sqlite-vec loaded
-- on the connection (storage/db.py does this).

CREATE TABLE sources (
    id               INTEGER PRIMARY KEY,
    name             TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    kind             TEXT    NOT NULL CHECK (kind IN (
                         'rss', 'atom', 'wordpress', 'arxiv_rss', 'hf_daily_papers')),
    url              TEXT    NOT NULL UNIQUE,
    site_url         TEXT,
    host             TEXT    NOT NULL,
    poll_interval_s  INTEGER NOT NULL CHECK (poll_interval_s >= 3600),
    next_poll_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    etag             TEXT,
    last_modified    TEXT,
    last_polled_at   TEXT,
    last_status      INTEGER,
    failure_count    INTEGER NOT NULL DEFAULT 0,
    state            TEXT    NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'paused', 'removed')),
    is_default       INTEGER NOT NULL DEFAULT 0 CHECK (is_default IN (0, 1)),
    added_at         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX sources_due ON sources(next_poll_at) WHERE state = 'active';

-- Default sources (PLAN.md section 4.4).
INSERT INTO sources (name, kind, url, site_url, host, poll_interval_s, is_default) VALUES
    ('MarkTechPost', 'rss', 'https://www.marktechpost.com/feed/', 'https://www.marktechpost.com/',
        'www.marktechpost.com', 14400, 1),
    ('KDnuggets', 'rss', 'https://www.kdnuggets.com/feed', 'https://www.kdnuggets.com/',
        'www.kdnuggets.com', 21600, 1),
    ('Hugging Face Blog', 'rss', 'https://huggingface.co/blog/feed.xml', 'https://huggingface.co/blog',
        'huggingface.co', 21600, 1),
    ('OpenAI News', 'rss', 'https://openai.com/news/rss.xml', 'https://openai.com/news/',
        'openai.com', 21600, 1),
    ('Ahead of AI', 'rss', 'https://magazine.sebastianraschka.com/feed',
        'https://magazine.sebastianraschka.com/', 'magazine.sebastianraschka.com', 86400, 1),
    ('arXiv cs.AI', 'arxiv_rss', 'https://rss.arxiv.org/rss/cs.AI', 'https://arxiv.org/list/cs.AI/new',
        'rss.arxiv.org', 86400, 1),
    ('arXiv cs.LG', 'arxiv_rss', 'https://rss.arxiv.org/rss/cs.LG', 'https://arxiv.org/list/cs.LG/new',
        'rss.arxiv.org', 86400, 1),
    ('arXiv cs.CL', 'arxiv_rss', 'https://rss.arxiv.org/rss/cs.CL', 'https://arxiv.org/list/cs.CL/new',
        'rss.arxiv.org', 86400, 1),
    ('Hugging Face Daily Papers', 'hf_daily_papers', 'https://huggingface.co/api/daily_papers',
        'https://huggingface.co/papers', 'huggingface.co', 21600, 1);

-- The persisted rate limiter. `host` is a limit key: every arXiv host shares
-- the key 'arxiv.org' because arXiv counts all requests together.
CREATE TABLE host_limits (
    host              TEXT    PRIMARY KEY,
    min_interval_ms   INTEGER NOT NULL CHECK (min_interval_ms >= 0),
    next_allowed_ms   INTEGER NOT NULL DEFAULT 0,
    in_flight         INTEGER NOT NULL DEFAULT 0 CHECK (in_flight IN (0, 1)),
    in_flight_since   INTEGER,
    backoff_level     INTEGER NOT NULL DEFAULT 0,
    backoff_until_ms  INTEGER NOT NULL DEFAULT 0,
    crawl_delay_ms    INTEGER
);
INSERT INTO host_limits (host, min_interval_ms) VALUES
    ('arxiv.org', 3000),
    ('api.semanticscholar.org', 3000),
    ('huggingface.co', 1000);

CREATE TABLE fetch_log (
    id           INTEGER PRIMARY KEY,
    host         TEXT    NOT NULL,
    url          TEXT    NOT NULL,
    status       INTEGER,
    error        TEXT,
    bytes        INTEGER NOT NULL DEFAULT 0,
    not_modified INTEGER NOT NULL DEFAULT 0 CHECK (not_modified IN (0, 1)),
    started_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    duration_ms  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX fetch_log_by_host_time ON fetch_log(host, started_at);

CREATE TABLE documents (
    id             INTEGER PRIMARY KEY,
    kind           TEXT    NOT NULL CHECK (kind IN ('paper', 'blog_post', 'video', 'note')),
    title          TEXT    NOT NULL CHECK (length(trim(title)) > 0),
    url            TEXT    NOT NULL UNIQUE,
    source_id      INTEGER REFERENCES sources(id),
    publisher      TEXT,
    authors_json   TEXT    NOT NULL DEFAULT '[]' CHECK (json_valid(authors_json)),
    published_at   TEXT,
    fetched_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    abstract       TEXT,
    body_text      TEXT,
    content_hash   TEXT    NOT NULL,
    image_url      TEXT,
    tags_json      TEXT    NOT NULL DEFAULT '[]' CHECK (json_valid(tags_json)),
    story_id       INTEGER,
    CHECK (length(url) > 0),
    -- citation contract: a paper always carries a scheme-qualified link
    CHECK (url LIKE 'https://%' OR url LIKE 'http://%')
);
CREATE INDEX documents_by_published ON documents(published_at);
CREATE INDEX documents_by_source ON documents(source_id, published_at);
CREATE INDEX documents_by_hash ON documents(content_hash);

CREATE TABLE document_identifiers (
    document_id  INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    scheme       TEXT    NOT NULL CHECK (scheme IN ('arxiv', 'doi', 's2', 'hf', 'guid', 'wp')),
    value        TEXT    NOT NULL,
    PRIMARY KEY (scheme, value)
);
CREATE INDEX document_identifiers_by_doc ON document_identifiers(document_id);

CREATE TABLE path_documents (
    path_id      INTEGER NOT NULL REFERENCES paths(id),
    document_id  INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    added_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    added_by     TEXT    NOT NULL,
    PRIMARY KEY (path_id, document_id)
);
CREATE INDEX path_documents_by_doc ON path_documents(document_id);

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

CREATE VIRTUAL TABLE chunks_fts USING fts5(
    text, content='chunks', content_rowid='id', tokenize='porter unicode61'
);

CREATE VIRTUAL TABLE chunk_vectors USING vec0(
    chunk_id INTEGER PRIMARY KEY,
    embedding FLOAT[384] distance_metric=cosine
);

CREATE TRIGGER chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.id, old.text);
    DELETE FROM chunk_vectors WHERE chunk_id = old.id;
END;

-- Search-API memo: an identical query is not sent again within 24 hours
-- (docs/API_FLOW.md section 5); the hits are re-linked from here instead.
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

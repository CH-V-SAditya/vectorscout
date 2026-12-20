-- 0004: feeds, stories and robots.txt (Phase 4).
-- Source of truth: docs/DATABASE.md sections 5 and 8.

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

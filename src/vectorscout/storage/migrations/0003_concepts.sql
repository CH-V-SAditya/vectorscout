-- 0003: concepts, aliases, mentions and AI decisions (Phase 3).
-- Source of truth: docs/DATABASE.md section 7. Concepts are shared by all paths.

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

-- Close-call disambiguations (and later prerequisite checks) are asked once and remembered.
CREATE TABLE ai_decisions (
    kind         TEXT NOT NULL CHECK (kind IN ('disambiguation', 'prerequisite_check', 'concept_extraction')),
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

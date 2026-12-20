-- 0007: caches for the concept commands (Phase 7).
-- Source of truth: docs/DATABASE.md section 10.

-- One answer per (command, subject, template version), shared by every path. Refreshed when the evidence
-- behind it changes (source_fingerprint), meaning new sources about the subject arrived.
CREATE TABLE output_cache (
    command            TEXT    NOT NULL,
    subject_key        TEXT    NOT NULL,          -- concept ID, or normalized text when unlinked
    template_version   INTEGER NOT NULL,
    output_json        TEXT    NOT NULL CHECK (json_valid(output_json)),
    source_fingerprint TEXT    NOT NULL,
    model              TEXT    NOT NULL,
    created_at         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    hits               INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (command, subject_key, template_version)
);

-- Plain-English lines and the command line they became (pattern or one small-model call).
CREATE TABLE nl_translations (
    text_norm       TEXT    PRIMARY KEY,
    command_line    TEXT    NOT NULL,
    origin          TEXT    NOT NULL CHECK (origin IN ('pattern', 'ai')),
    accepted_count  INTEGER NOT NULL DEFAULT 0,
    last_used_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- A concept's Wikipedia introduction, fetched once: evidence for the concept commands when the library
-- has little about the concept (cited with the article's URL). Empty text records "no article".
CREATE TABLE concept_intros (
    concept_id  TEXT    PRIMARY KEY REFERENCES concepts(id) ON DELETE CASCADE,
    url         TEXT    NOT NULL CHECK (url LIKE 'https://%'),
    title       TEXT    NOT NULL,
    text        TEXT    NOT NULL,
    fetched_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- 0006: AI-proposed concept links (Phase 5b).
-- Source of truth: docs/DATABASE.md sections 7 and 9. SQLite cannot change a CHECK constraint in place, so
-- the three tables are rebuilt with the same columns: links may now be verified by 'ai_proposal', evidence
-- may be of kind 'ai_proposal' or 'ai_research', and the AI cache holds 'concept_links' answers.

CREATE TABLE concept_edges_new (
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
INSERT INTO concept_edges_new SELECT id, from_concept, to_concept, type, confidence, status, verified_by,
                                     created_at FROM concept_edges;

CREATE TABLE edge_evidence_new (
    edge_id    INTEGER NOT NULL REFERENCES concept_edges_new(id) ON DELETE CASCADE,
    kind       TEXT    NOT NULL CHECK (kind IN (
                   'wikidata_subclass', 'wikidata_instance', 'wikidata_part_of', 'wikidata_based_on',
                   'wikidata_uses', 'wikidata_facet', 'wikipedia_lead_link', 'wikipedia_link', 'refd',
                   'date_order', 'ai_check', 'ai_proposal', 'ai_research')),
    detail     TEXT    NOT NULL CHECK (length(detail) > 0),
    weight     REAL    NOT NULL,
    source_url TEXT    NOT NULL CHECK (source_url LIKE 'https://%' OR source_url LIKE 'ai:%'),
    PRIMARY KEY (edge_id, kind, detail)
);
INSERT INTO edge_evidence_new SELECT edge_id, kind, detail, weight, source_url FROM edge_evidence;

DROP TABLE edge_evidence;
DROP TABLE concept_edges;
ALTER TABLE concept_edges_new RENAME TO concept_edges;
ALTER TABLE edge_evidence_new RENAME TO edge_evidence;
CREATE INDEX concept_edges_to ON concept_edges(to_concept, type, status);
CREATE INDEX concept_edges_from ON concept_edges(from_concept, type, status);

CREATE TABLE ai_decisions_new (
    kind         TEXT NOT NULL CHECK (kind IN ('disambiguation', 'prerequisite_check', 'concept_extraction',
                                               'concept_links')),
    key_hash     TEXT NOT NULL,
    result_json  TEXT NOT NULL CHECK (json_valid(result_json)),
    model        TEXT NOT NULL,
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (kind, key_hash)
);
INSERT INTO ai_decisions_new SELECT kind, key_hash, result_json, model, created_at FROM ai_decisions;
DROP TABLE ai_decisions;
ALTER TABLE ai_decisions_new RENAME TO ai_decisions;

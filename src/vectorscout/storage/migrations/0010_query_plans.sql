-- Phase 10: `whatif` turns a long idea into short searches with one small-model call, remembered for good
-- (docs/DATABASE.md §9.1). Rebuilds ai_decisions to allow kind 'query_plan'; key = sha256 of the normalized idea.
CREATE TABLE ai_decisions_new (
    kind         TEXT NOT NULL CHECK (kind IN ('disambiguation', 'prerequisite_check', 'concept_extraction',
                                               'concept_links', 'query_plan')),
    key_hash     TEXT NOT NULL,
    result_json  TEXT NOT NULL CHECK (json_valid(result_json)),
    model        TEXT NOT NULL,
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (kind, key_hash)
);
INSERT INTO ai_decisions_new SELECT kind, key_hash, result_json, model, created_at FROM ai_decisions;
DROP TABLE ai_decisions;
ALTER TABLE ai_decisions_new RENAME TO ai_decisions;

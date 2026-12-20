-- 0005: knowledge graph (Phase 5).
-- Source of truth: docs/DATABASE.md section 9. Edges are shared by all paths.

-- `A prerequisite_of B` reads "A must be understood before B".
-- A link is accepted (shown), pending (uncertain: waits for an AI check) or
-- rejected (kept, so the same question is never asked twice).
CREATE TABLE concept_edges (
    id            INTEGER PRIMARY KEY,
    from_concept  TEXT NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    to_concept    TEXT NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    type          TEXT NOT NULL CHECK (type IN ('prerequisite_of', 'subclass_of', 'part_of', 'related_to')),
    confidence    REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    status        TEXT NOT NULL CHECK (status IN ('accepted', 'pending', 'rejected')),
    verified_by   TEXT CHECK (verified_by IN ('structure', 'ai_check', 'user')),
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (from_concept, to_concept, type),
    CHECK (from_concept <> to_concept),
    CHECK ((status = 'pending') = (verified_by IS NULL))
);
CREATE INDEX concept_edges_to ON concept_edges(to_concept, type, status);
CREATE INDEX concept_edges_from ON concept_edges(from_concept, type, status);

-- Citation contract: every link says where it came from.
CREATE TABLE edge_evidence (
    edge_id    INTEGER NOT NULL REFERENCES concept_edges(id) ON DELETE CASCADE,
    kind       TEXT    NOT NULL CHECK (kind IN (
                   'wikidata_subclass', 'wikidata_instance', 'wikidata_part_of', 'wikidata_based_on',
                   'wikidata_uses', 'wikidata_facet', 'wikipedia_lead_link', 'wikipedia_link', 'refd',
                   'date_order', 'ai_check')),
    detail     TEXT    NOT NULL CHECK (length(detail) > 0),  -- the statement, RefD score, years, AI answer
    weight     REAL    NOT NULL,
    source_url TEXT    NOT NULL CHECK (source_url LIKE 'https://%' OR source_url LIKE 'ai:%'),
    PRIMARY KEY (edge_id, kind, detail)
);

-- Concepts outside the bundled graph whose neighbourhood was built online, and AI checks per concept.
CREATE TABLE graph_builds (
    concept_id   TEXT PRIMARY KEY REFERENCES concepts(id) ON DELETE CASCADE,
    status       TEXT NOT NULL CHECK (status IN ('building', 'built', 'failed')),
    built_at     TEXT,
    depth        INTEGER NOT NULL,
    ai_checks    INTEGER NOT NULL DEFAULT 0
);

-- Importance of a concept inside a domain (for `core`), computed without AI.
CREATE TABLE concept_importance (
    domain_id    TEXT NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    concept_id   TEXT NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    score        REAL NOT NULL,
    doc_count    INTEGER NOT NULL,
    source_count INTEGER NOT NULL,
    computed_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (domain_id, concept_id)
);

-- Learning progress per path (written by learn, teach and explain from Phases 7–8).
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

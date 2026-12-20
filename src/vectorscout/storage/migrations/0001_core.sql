-- 0001_core: app state, paths, sessions and the usage log (docs/DATABASE.md §4).

CREATE TABLE app_state (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);

CREATE TABLE paths (
    id           INTEGER PRIMARY KEY,
    name         TEXT    NOT NULL COLLATE NOCASE,
    status       TEXT    NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    created_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    archived_at  TEXT,
    merged_into  INTEGER REFERENCES paths(id),
    CHECK ((status = 'archived') = (archived_at IS NOT NULL))
);
CREATE UNIQUE INDEX paths_active_name ON paths(name) WHERE status = 'active';

CREATE TABLE path_merges (
    merged_path_id  INTEGER NOT NULL REFERENCES paths(id),
    source_path_id  INTEGER NOT NULL REFERENCES paths(id),
    merged_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (merged_path_id, source_path_id),
    CHECK (merged_path_id <> source_path_id)
);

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

CREATE TABLE session_entries (
    id           INTEGER PRIMARY KEY,
    session_id   INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    seq          INTEGER NOT NULL,
    kind         TEXT    NOT NULL CHECK (kind IN ('command', 'note')),
    typed_text   TEXT    NOT NULL,
    line_text    TEXT,
    path_id      INTEGER REFERENCES paths(id),
    status       TEXT    NOT NULL CHECK (status IN ('ok', 'partial', 'failed', 'cancelled')),
    pinned       INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1)),
    original_ref TEXT,
    created_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (session_id, seq)
);

CREATE TABLE entry_steps (
    id            INTEGER PRIMARY KEY,
    entry_id      INTEGER NOT NULL REFERENCES session_entries(id) ON DELETE CASCADE,
    step_index    INTEGER NOT NULL,
    group_index   INTEGER NOT NULL,
    command       TEXT    NOT NULL,
    args_json     TEXT    NOT NULL CHECK (json_valid(args_json)),
    target        TEXT,
    path_id       INTEGER REFERENCES paths(id),
    status        TEXT    NOT NULL CHECK (status IN ('ok', 'failed', 'skipped', 'withheld')),
    message       TEXT,
    output_json   TEXT CHECK (output_json IS NULL OR json_valid(output_json)),
    model         TEXT,
    input_tokens  INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    latency_ms    INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (entry_id, step_index)
);
CREATE INDEX entry_steps_by_command ON entry_steps(command);

-- Created by Phase 0 with exactly this definition; adopted unchanged.
CREATE TABLE IF NOT EXISTS usage_log (
    id                 INTEGER PRIMARY KEY,
    created_at         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    session_id         INTEGER,
    command            TEXT    NOT NULL,
    status             TEXT    NOT NULL,
    model              TEXT,
    input_tokens       INTEGER NOT NULL DEFAULT 0,
    output_tokens      INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens  INTEGER NOT NULL DEFAULT 0,
    latency_ms         INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS usage_log_by_time ON usage_log(created_at);

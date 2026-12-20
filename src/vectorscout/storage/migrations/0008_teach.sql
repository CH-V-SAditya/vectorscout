-- 0008: guided lessons (Phase 8).
-- Source of truth: docs/DATABASE.md section 11.

-- One `teach` run: the lesson plan and how far the user got. A run belongs to the path that was active
-- (NULL: no path), so `teach X` or `continue` in that path resumes it. Lessons themselves are kept in
-- output_cache ('teach.intro', 'teach.lesson', 'teach.main'), so a resumed run costs nothing to replay.
CREATE TABLE teach_runs (
    id             INTEGER PRIMARY KEY,
    path_id        INTEGER REFERENCES paths(id) ON DELETE CASCADE,
    concept_id     TEXT    NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    plan_json      TEXT    NOT NULL CHECK (json_valid(plan_json)),   -- ordered lessons: [{"kind", "concept_id"}]
    current_index  INTEGER NOT NULL DEFAULT 0 CHECK (current_index >= 0),
    status         TEXT    NOT NULL DEFAULT 'in_progress' CHECK (status IN ('in_progress', 'completed', 'stopped')),
    started_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX teach_runs_active ON teach_runs (path_id, status, updated_at);

-- Phase 9: PDFs made by `doc` (docs/DATABASE.md §11). The file itself lives in the documents folder.
CREATE TABLE generated_docs (
    id           INTEGER PRIMARY KEY,
    title        TEXT NOT NULL,
    file_path    TEXT NOT NULL,
    scope        TEXT NOT NULL,          -- 'line', 'last', 'entries:#3-#7', 'pinned', 'session:<id>', 'path:<id>'
    format       TEXT NOT NULL CHECK (format IN ('study_notes', 'journal', 'outputs')),
    session_id   INTEGER REFERENCES sessions(id) ON DELETE SET NULL,
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX generated_docs_session ON generated_docs (session_id);

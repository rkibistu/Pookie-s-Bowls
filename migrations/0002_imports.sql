-- Imports: pasted recipe pages the AI reads into a Draft (CONTEXT.md, ADR 0004).
-- Only adds a table; nothing existing changes.

CREATE TABLE imports (
    id                INTEGER PRIMARY KEY,
    person            TEXT    NOT NULL CHECK (person IN ('me', 'her')),  -- who started it
    text              TEXT    NOT NULL,  -- exactly as pasted, never trimmed
    link              TEXT,              -- copied into the Draft, never opened
    status            TEXT    NOT NULL DEFAULT 'waiting'
                      CHECK (status IN ('waiting', 'reading', 'ready', 'failed')),
    result            TEXT,              -- the AI's output (JSON) once ready
    error_category    TEXT,              -- the AI service's error.category once failed
    error_reason      TEXT,
    run_id            TEXT,              -- the last Run's id, to find it in the service's logs
    created_at        TEXT    NOT NULL DEFAULT (datetime('now'))
);

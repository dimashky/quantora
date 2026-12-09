-- The Asset-view assistant: chat sessions, their messages, and the drawings it made.
CREATE TABLE assistant_sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    confirmed INTEGER NOT NULL DEFAULT 0,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);

CREATE TABLE assistant_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES assistant_sessions (id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    actions_json TEXT,
    ts INTEGER NOT NULL
);
CREATE INDEX assistant_messages_session ON assistant_messages (session_id, id);

-- Chart drawings, in UTC milliseconds and raw price. `deleted` keeps a removed one restorable
-- so an Undo works; `created_by` is always 'ai' for now (the owner's own tools come later).
CREATE TABLE chart_drawings (
    id TEXT PRIMARY KEY,
    instrument_id INTEGER NOT NULL,
    tf TEXT NOT NULL,
    shape TEXT NOT NULL CHECK (shape IN ('hline', 'trend', 'zone', 'marker')),
    points_json TEXT NOT NULL,
    label TEXT NOT NULL,
    created_by TEXT NOT NULL DEFAULT 'ai',
    session_id TEXT,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    deleted INTEGER NOT NULL DEFAULT 0,
    ts INTEGER NOT NULL
);
CREATE INDEX chart_drawings_asset ON chart_drawings (instrument_id, tf, deleted);

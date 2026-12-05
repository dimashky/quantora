CREATE TABLE schema_version (version INTEGER NOT NULL);

CREATE TABLE settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE watchlists (
    id INTEGER PRIMARY KEY,
    name TEXT UNIQUE NOT NULL,
    sort INTEGER NOT NULL
);

CREATE TABLE watchlist_items (
    watchlist_id INTEGER NOT NULL,
    instrument_id INTEGER NOT NULL,
    sort INTEGER NOT NULL,
    PRIMARY KEY (watchlist_id, instrument_id)
);

CREATE TABLE tasks (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    params TEXT,
    state TEXT NOT NULL,
    priority TEXT,
    progress REAL,
    notes TEXT,
    error TEXT,
    checkpoint TEXT,
    created_at TEXT,
    started_at TEXT,
    finished_at TEXT
);

CREATE TABLE audit_log (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    detail TEXT
);

CREATE INDEX idx_audit_log_kind_ts ON audit_log (kind, ts);

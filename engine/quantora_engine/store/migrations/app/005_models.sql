CREATE TABLE model_installs (
    model_id TEXT PRIMARY KEY,
    revision TEXT NOT NULL,
    files TEXT NOT NULL,
    bytes INTEGER NOT NULL,
    installed_at INTEGER NOT NULL,
    verified_at INTEGER NOT NULL
);
CREATE TABLE model_backend_stats (
    model_id TEXT NOT NULL,
    backend TEXT NOT NULL,
    runs INTEGER NOT NULL DEFAULT 0,
    last_load_ms INTEGER,
    last_peak_mb INTEGER,
    last_used_at INTEGER,
    last_error TEXT,
    PRIMARY KEY (model_id, backend)
);

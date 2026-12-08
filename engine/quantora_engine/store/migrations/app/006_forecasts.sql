-- Stored forecasts and evaluations. Outcomes are not copied; a read joins stored bars.
CREATE TABLE forecasts (
    id TEXT PRIMARY KEY,
    created_at INTEGER NOT NULL,
    evaluation_id TEXT,
    origin_index INTEGER,
    request_json TEXT NOT NULL,
    model_id TEXT NOT NULL,
    model_name TEXT NOT NULL,
    revision TEXT,
    weights_sha256 TEXT,
    code_commit TEXT,
    backend_requested TEXT NOT NULL,
    backend_used TEXT NOT NULL,
    fallback_json TEXT,
    evidence_json TEXT NOT NULL,
    timings_json TEXT NOT NULL,
    resources_json TEXT NOT NULL,
    "values" BLOB NOT NULL,
    n INTEGER NOT NULL,
    h INTEGER NOT NULL,
    c INTEGER NOT NULL,
    channels_json TEXT NOT NULL,
    checksum TEXT NOT NULL,
    ts_future BLOB NOT NULL,
    distribution TEXT NOT NULL
);
CREATE INDEX forecasts_created ON forecasts (created_at DESC, id DESC);
CREATE INDEX forecasts_evaluation ON forecasts (evaluation_id);

CREATE TABLE evaluations (
    id TEXT PRIMARY KEY,
    created_at INTEGER NOT NULL,
    status TEXT NOT NULL,
    config_json TEXT NOT NULL,
    metrics_json TEXT,
    origin_index INTEGER NOT NULL,
    small_sample INTEGER NOT NULL,
    snapshot_json TEXT
);

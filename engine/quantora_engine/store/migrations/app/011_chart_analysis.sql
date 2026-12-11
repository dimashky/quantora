-- An engine-owned overlay is independent of manually saved chart preferences.
CREATE TABLE chart_analysis (
    dataset_key TEXT PRIMARY KEY,
    revision INTEGER NOT NULL,
    current_json TEXT,
    previous_json TEXT,
    applied_draft TEXT
);
CREATE TABLE chart_analysis_draft (
    id TEXT PRIMARY KEY,
    dataset_key TEXT NOT NULL,
    base_revision INTEGER NOT NULL,
    snapshot_json TEXT NOT NULL,
    expires_ms INTEGER NOT NULL
);
CREATE INDEX chart_analysis_draft_expiry ON chart_analysis_draft (expires_ms);

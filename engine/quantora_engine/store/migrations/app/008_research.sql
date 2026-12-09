-- Research sessions, runs, the evidence each run collected, and the reports built from it.
CREATE TABLE research_sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);

CREATE TABLE research_runs (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES research_sessions (id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    plan_json TEXT,
    status TEXT NOT NULL,
    backend TEXT,
    models_json TEXT,
    settings_json TEXT,
    cost_usd_micros INTEGER NOT NULL DEFAULT 0,
    started INTEGER NOT NULL,
    finished INTEGER
);
CREATE INDEX research_runs_session ON research_runs (session_id, started);
CREATE INDEX research_runs_started ON research_runs (started DESC);

-- One row per piece of evidence. `id` is short and stable inside a run (E1, E2, ...).
CREATE TABLE research_evidence (
    run_id TEXT NOT NULL REFERENCES research_runs (id) ON DELETE CASCADE,
    id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (
        kind IN ('observed', 'calculated', 'statistical_estimate', 'model_forecast')
    ),
    tool TEXT NOT NULL,
    params_hash TEXT NOT NULL,
    dataset_json TEXT NOT NULL,
    as_of_ms INTEGER NOT NULL,
    summary_json TEXT NOT NULL,
    quality_flags_json TEXT NOT NULL,
    PRIMARY KEY (run_id, id)
);

CREATE TABLE research_reports (
    run_id TEXT PRIMARY KEY REFERENCES research_runs (id) ON DELETE CASCADE,
    report_json TEXT NOT NULL,
    rendered_md TEXT NOT NULL,
    validator_json TEXT NOT NULL
);

CREATE TABLE research_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES research_sessions (id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    run_id TEXT,
    ts INTEGER NOT NULL
);
CREATE INDEX research_messages_session ON research_messages (session_id, id);

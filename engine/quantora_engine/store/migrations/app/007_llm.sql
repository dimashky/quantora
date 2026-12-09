-- Every language-model call and every refusal. The ledger is the single source of spend.
-- No prompt or response text is stored here. Costs are integer micro-dollars.
CREATE TABLE llm_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    backend TEXT NOT NULL,
    model TEXT NOT NULL,
    tier TEXT NOT NULL,
    purpose TEXT NOT NULL,
    research_id TEXT,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    reasoning_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd_micros INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL CHECK (status IN ('ok', 'refused', 'failed', 'cached')),
    error_code TEXT
);
CREATE INDEX llm_calls_ts ON llm_calls (ts);
CREATE INDEX llm_calls_research ON llm_calls (research_id);

-- Structured results, so a repeated question costs nothing. Expires on `expires_at`.
CREATE TABLE llm_cache (
    key TEXT PRIMARY KEY,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    datasets_json TEXT NOT NULL,
    result_json TEXT NOT NULL
);

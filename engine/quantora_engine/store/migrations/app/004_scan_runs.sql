-- Finished research scans (the last 10 are kept): one row per run, its matching rows and the
-- instruments it could not scan. Results are a cache of what was seen at created_at.
CREATE TABLE scan_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at INTEGER NOT NULL,          -- epoch milliseconds
    status TEXT NOT NULL,
    config TEXT NOT NULL,                 -- JSON: the request and the sort actually used
    matched INTEGER NOT NULL,             -- every match, including rows beyond the 500 kept
    scanned INTEGER NOT NULL,
    skipped_count INTEGER NOT NULL,
    definitions_version TEXT NOT NULL,
    notes TEXT NOT NULL                   -- JSON list of sentences
);

CREATE TABLE scan_hits (
    run_id INTEGER NOT NULL REFERENCES scan_runs(id) ON DELETE CASCADE,
    rank INTEGER NOT NULL,
    instrument_id INTEGER NOT NULL,       -- no foreign key: instruments live in the other db
    symbol TEXT NOT NULL,
    features TEXT NOT NULL,               -- JSON
    caveats TEXT NOT NULL,                -- JSON
    PRIMARY KEY (run_id, rank)
);

CREATE TABLE scan_skipped (
    run_id INTEGER NOT NULL REFERENCES scan_runs(id) ON DELETE CASCADE,
    instrument_id INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (run_id, instrument_id)
);

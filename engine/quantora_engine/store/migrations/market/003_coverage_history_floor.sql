-- Older history a sync still has to fetch, down to this time (syncs fill newest first).
-- NULL: nothing pending (the walk back finished, or the dataset was synced oldest first).
ALTER TABLE coverage ADD COLUMN history_floor_ts TIMESTAMPTZ;

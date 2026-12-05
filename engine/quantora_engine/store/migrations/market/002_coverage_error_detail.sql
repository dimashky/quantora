-- Keep the code and time of the last sync failure, not just its message.
ALTER TABLE coverage ADD COLUMN last_error_code VARCHAR;
ALTER TABLE coverage ADD COLUMN last_error_at TIMESTAMPTZ;

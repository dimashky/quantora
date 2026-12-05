-- What a task produced (JSON), e.g. an import report awaiting confirmation or an export's
-- path and row count, so GET /tasks/{id} can return it after a missed event.
ALTER TABLE tasks ADD COLUMN result TEXT;

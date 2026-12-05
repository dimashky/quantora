-- The resource estimate a task was submitted with (JSON), so an interrupted task can be
-- resumed after a restart with the same lease request.
ALTER TABLE tasks ADD COLUMN estimate TEXT;

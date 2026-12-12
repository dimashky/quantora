ALTER TABLE manual_drawings ADD COLUMN label TEXT NOT NULL DEFAULT ''
    CHECK (length(label) <= 80);

ALTER TABLE manual_drawings ADD COLUMN color TEXT NOT NULL DEFAULT 'cyan'
    CHECK (color IN ('amber', 'green', 'red', 'blue', 'cyan', 'purple', 'pink', 'gray'));

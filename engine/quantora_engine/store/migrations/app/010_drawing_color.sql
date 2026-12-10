-- A drawing's colour: one of a fixed set of names the app maps to its theme colours.
ALTER TABLE chart_drawings ADD COLUMN color TEXT NOT NULL DEFAULT 'amber';

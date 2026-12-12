CREATE TABLE manual_drawings (
    instrument_id INTEGER NOT NULL,
    tf TEXT NOT NULL,
    id TEXT NOT NULL,
    shape TEXT NOT NULL CHECK (shape IN ('level', 'trend', 'rectangle', 'fibonacci')),
    anchors_json TEXT NOT NULL,
    PRIMARY KEY (instrument_id, tf, id)
);

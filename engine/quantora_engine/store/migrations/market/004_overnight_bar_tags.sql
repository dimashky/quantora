-- Keep previously imported or synced overnight equity bars out of the regular-hours view.
-- DuckDB supplies the same calendar intervals that classify new ingestion.
UPDATE bars
SET session = 'overnight'
WHERE session = 'na'
  AND timeframe IN ('1m', '5m', '15m', '30m')
  AND instrument_id IN (SELECT id FROM instruments WHERE asset_class IN ('equity', 'etf'))
  AND ts >= TIMESTAMPTZ '2026-12-07 02:00:00+00'
  AND EXISTS (
    SELECT 1 FROM _overnight_23_5 span
    WHERE epoch_ms(bars.ts) >= span.start_ts AND epoch_ms(bars.ts) < span.end_ts
  );

-- Remember the cutoff of a successful fetch, even when no trades printed.
ALTER TABLE coverage ADD COLUMN checked_through_ts TIMESTAMPTZ;

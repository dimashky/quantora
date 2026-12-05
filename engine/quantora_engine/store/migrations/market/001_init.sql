CREATE TABLE schema_version (version INTEGER NOT NULL);

CREATE SEQUENCE instruments_id_seq START 1;

CREATE TABLE instruments (
    id BIGINT PRIMARY KEY DEFAULT nextval('instruments_id_seq'),
    symbol VARCHAR NOT NULL,
    name VARCHAR,
    asset_class VARCHAR NOT NULL,
    exchange VARCHAR,
    provider VARCHAR NOT NULL,
    provider_symbol VARCHAR NOT NULL,
    currency VARCHAR,
    base_asset VARCHAR,
    quote_asset VARCHAR,
    tz VARCHAR,
    price_precision INTEGER,
    status VARCHAR NOT NULL DEFAULT 'active',
    added_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (provider, provider_symbol)
);

-- No primary key or unique index on purpose: it keeps memory use and bulk loads lean.
-- The logical key is (instrument_id, timeframe, source, ts), enforced by the writer.
CREATE TABLE bars (
    instrument_id BIGINT NOT NULL,
    timeframe VARCHAR NOT NULL,
    source VARCHAR NOT NULL,
    ts TIMESTAMPTZ NOT NULL,
    open DOUBLE NOT NULL,
    high DOUBLE NOT NULL,
    low DOUBLE NOT NULL,
    close DOUBLE NOT NULL,
    volume DOUBLE NOT NULL,
    turnover DOUBLE,
    trade_count BIGINT,
    vwap DOUBLE,
    session VARCHAR NOT NULL,
    ingested_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE corporate_actions (
    instrument_id BIGINT NOT NULL,
    ex_date DATE NOT NULL,
    kind VARCHAR NOT NULL,
    ratio DOUBLE,
    cash DOUBLE,
    source VARCHAR NOT NULL,
    UNIQUE (instrument_id, ex_date, kind, source)
);

CREATE TABLE coverage (
    instrument_id BIGINT NOT NULL,
    timeframe VARCHAR NOT NULL,
    source VARCHAR NOT NULL,
    is_primary BOOLEAN NOT NULL DEFAULT false,
    start_ts TIMESTAMPTZ,
    end_ts TIMESTAMPTZ,
    bar_count BIGINT NOT NULL DEFAULT 0,
    volume_scope VARCHAR NOT NULL DEFAULT 'unknown',
    turnover_kind VARCHAR NOT NULL DEFAULT 'none',
    derived_from VARCHAR,
    last_synced_at TIMESTAMPTZ,
    last_error VARCHAR,
    notes VARCHAR,
    UNIQUE (instrument_id, timeframe, source)
);

CREATE SEQUENCE data_issues_id_seq START 1;

CREATE TABLE data_issues (
    id BIGINT PRIMARY KEY DEFAULT nextval('data_issues_id_seq'),
    instrument_id BIGINT NOT NULL,
    timeframe VARCHAR NOT NULL,
    source VARCHAR NOT NULL,
    ts_start TIMESTAMPTZ,
    ts_end TIMESTAMPTZ,
    kind VARCHAR NOT NULL,
    detail VARCHAR,
    detected_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE symbol_universe (
    provider VARCHAR NOT NULL,
    provider_symbol VARCHAR NOT NULL,
    symbol VARCHAR NOT NULL,
    name VARCHAR,
    asset_class VARCHAR,
    exchange VARCHAR,
    currency VARCHAR,
    base_asset VARCHAR,
    quote_asset VARCHAR,
    tz VARCHAR,
    price_precision INTEGER,
    status VARCHAR,
    fetched_at TIMESTAMPTZ,
    UNIQUE (provider, provider_symbol)
);

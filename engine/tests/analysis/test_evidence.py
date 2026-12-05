import pyarrow as pa
import pytest

from quantora_engine.analysis.evidence import (
    EvidenceMeta,
    IndicatorInstance,
    Provisional,
    from_schema_metadata,
    to_schema_metadata,
)


def make() -> EvidenceMeta:
    return EvidenceMeta(
        engine_version="0.1.0",
        schema_version=1,
        instrument_id=7,
        timeframe="1D",
        source="alpaca",
        adjust="split",
        sessions="rth",
        volume_scope="consolidated",
        derived_from=None,
        range_start=1_000,
        range_end=2_000,
        series_start=500,
        first_valid={"sma_50.value": 1_700},
        indicators=[
            IndicatorInstance(
                id="sma",
                key="sma(n=50)",
                params={"n": 50},
                family="trend",
                inputs=["close"],
            )
        ],
        input_fingerprint="abc123",
        flagged_counts={"gap": 2},
        null_counts={"sma_50.value": {"warmup": 49}},
        notes=["reduced batches"],
        provisional=Provisional(
            active=True,
            message="Older history is still syncing; values of trend and momentum "
            "indicators may shift slightly.",
        ),
    )


def test_metadata_roundtrip() -> None:
    e = make()
    schema = pa.schema([pa.field("ts", pa.int64())]).with_metadata(to_schema_metadata(e))
    assert b"quantora.evidence" in (schema.metadata or {})
    assert from_schema_metadata(schema.metadata) == e


def test_kind_fixed_calculated() -> None:
    assert make().kind == "calculated"
    with pytest.raises(ValueError):
        EvidenceMeta.model_validate({**make().model_dump(), "kind": "observed"})


def test_missing_metadata_rejected() -> None:
    with pytest.raises(ValueError):
        from_schema_metadata({b"other": b"x"})

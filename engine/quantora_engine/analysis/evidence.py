"""Evidence carried with every analysis result (JSON in Arrow schema metadata)."""

from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, Field

EVIDENCE_KEY = b"quantora.evidence"
PROVISIONAL_MESSAGE = (
    "Older history is still syncing; values of trend and momentum indicators may shift slightly."
)


class IndicatorInstance(BaseModel):
    id: str
    key: str
    params: dict[str, int | float]  # ints stay ints (50, not 50.0)
    family: Literal["trend", "momentum", "volatility", "volume"]
    inputs: list[str]


class Provisional(BaseModel):
    active: bool = False
    message: str | None = None


class EvidenceMeta(BaseModel):
    kind: Literal["calculated"] = "calculated"
    engine_version: str
    schema_version: int
    # dataset
    instrument_id: int
    timeframe: str
    source: str
    adjust: str
    sessions: str
    volume_scope: Literal["single_venue", "consolidated", "unknown"]
    derived_from: str | None = None
    # range (epoch ms)
    range_start: int | None = None
    range_end: int | None = None
    series_start: int | None = None
    first_valid: dict[str, int | None] = Field(default_factory=dict)
    # per indicator instance
    indicators: list[IndicatorInstance] = Field(default_factory=list)
    input_fingerprint: str = ""
    flagged_counts: dict[str, int] = Field(default_factory=dict)
    null_counts: dict[str, dict[str, int]] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)
    provisional: Provisional = Field(default_factory=Provisional)


def to_schema_metadata(e: EvidenceMeta) -> dict[bytes, bytes]:
    return {EVIDENCE_KEY: e.model_dump_json().encode()}


def from_schema_metadata(md: Mapping[bytes, bytes] | None) -> EvidenceMeta:
    if not md or EVIDENCE_KEY not in md:
        raise ValueError("The result carries no evidence metadata.")
    return EvidenceMeta.model_validate_json(md[EVIDENCE_KEY])

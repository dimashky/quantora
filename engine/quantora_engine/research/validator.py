"""The Research Validator: deterministic rules that look for weak evidence and weak claims.

It never changes a finding. It reports concerns, and it removes report claims that cite
evidence that does not exist or that break the honesty filter, listing what it removed.
"""

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from quantora_engine.data.providers.base import TF_MS
from quantora_engine.research.analysts import Row

Severity = Literal["info", "warn", "high"]
DISAGREEMENT_PCT = 2.0
EQUITY_SLACK_MS = 4 * 86_400_000  # a weekend plus a holiday
# Words a claim may not use: advice, certainty, or a promise about the future.
BANNED = re.compile(
    r"\b(buy|sell|target|signal|recommend\w*|guarantee\w*|will|going to)\b", re.IGNORECASE
)


@dataclass(frozen=True)
class Concern:
    code: str
    severity: Severity
    text: str
    evidence_ids: list[str] = field(default_factory=list)


def _families(row: Row) -> frozenset[str]:
    tool = row["tool"]
    if tool == "indicators":
        return frozenset(
            str(v.get("family", "?")) for v in row["summary"].get("indicators", {}).values()
        )
    return {
        "volume_stats": frozenset({"volume"}),
        "levels": frozenset({"structure"}),
        "patterns": frozenset({"structure"}),
        "regimes": frozenset({"regime"}),
    }.get(tool, frozenset({tool}))


def check_evidence(
    rows: list[Row],
    *,
    as_of_ms: int,
    now_ms: int,
    asset_class: str | None,
    planned_tools: list[str],
    failed_tools: dict[str, str],
    missing: list[str],
    disagreement: dict[str, Any],
) -> list[Concern]:
    out: list[Concern] = []
    for text in missing:
        out.append(Concern("missing_information", "warn", text))
    for tool, why in sorted(failed_tools.items()):
        out.append(Concern("tool_failed", "warn", f"{tool} did not run: {why}"))
    ran = {r["tool"] for r in rows}
    for tool in planned_tools:
        if tool not in ran and tool not in failed_tools:
            out.append(Concern("tool_missing", "warn", f"{tool} was planned but gave no evidence."))
    for r in rows:
        if r["as_of_ms"] > as_of_ms > 0:
            out.append(
                Concern(
                    "possible_leakage",
                    "high",
                    f"{r['tool']} used data newer than the moment this research was fixed to.",
                    [r["id"]],
                )
            )
        if r["tool"] == "price_summary" and r["kind"] == "observed":
            tf = r["dataset"].get("tf", "")
            slack = EQUITY_SLACK_MS if asset_class == "equity" else 0
            limit = 2 * TF_MS.get(tf, 0) + slack
            last = int(r["summary"].get("last_ts_ms", 0))
            if limit and now_ms - last > limit:
                out.append(
                    Concern(
                        "stale_data",
                        "warn",
                        f"The latest stored {tf} bar is older than two bars (plus market "
                        "closures), so the data may be out of date.",
                        [r["id"]],
                    )
                )
        flagged = [f for f in r["quality_flags"] if ":" in f and not f.startswith("issue_")]
        if flagged:
            out.append(
                Concern(
                    "flagged_bars",
                    "info",
                    f"{r['tool']} used bars flagged for quality ({', '.join(flagged)}); the "
                    "flags are kept, nothing was fixed or dropped.",
                    [r["id"]],
                )
            )
        if "provisional" in r["quality_flags"]:
            out.append(
                Concern(
                    "provisional_data",
                    "warn",
                    "History is still syncing for this dataset.",
                    [r["id"]],
                )
            )
        if r["tool"] == "forecast" and not r["summary"].get("calibrated", False):
            out.append(
                Concern(
                    "forecast_uncalibrated",
                    "info",
                    f"{r['summary'].get('model_name', 'A model')}'s output is not calibrated.",
                    [r["id"]],
                )
            )
        if "small_sample" in r["quality_flags"]:
            out.append(
                Concern("small_sample", "warn", "A stored score rests on few forecasts.", [r["id"]])
            )
    spread = disagreement.get("spread_pct")
    if spread is not None and (
        spread > DISAGREEMENT_PCT or not disagreement.get("same_direction", True)
    ):
        out.append(
            Concern(
                "model_disagreement",
                "warn",
                f"The models differ by {spread:g}% of the last close"
                + ("" if disagreement.get("same_direction", True) else " and disagree on direction")
                + ".",
                list(disagreement.get("evidence_ids", [])),
            )
        )
    return out


def check_claims(report: dict[str, Any], rows: list[Row]) -> tuple[dict[str, Any], list[Concern]]:
    """Drop claims with no valid evidence or with banned wording; flag correlated support."""
    known = {r["id"]: r for r in rows}
    concerns: list[Concern] = []
    removed = 0
    for section in report["sections"]:
        kept: list[dict[str, Any]] = []
        for c in section["claims"]:
            ids = list(c["evidence_ids"])
            if not ids or any(i not in known for i in ids):
                removed += 1
                concerns.append(
                    Concern(
                        "claim_removed",
                        "warn",
                        f"A claim cited evidence that does not exist: {c['text'][:80]}",
                    )
                )
                continue
            if BANNED.search(c["text"]):
                removed += 1
                concerns.append(
                    Concern(
                        "claim_removed",
                        "warn",
                        f"A claim used wording Quantora does not allow: {c['text'][:80]}",
                    )
                )
                continue
            if c["kind"] == "fact" and any(
                known[i]["kind"] in {"model_forecast", "statistical_estimate"} for i in ids
            ):
                c = {**c, "kind": "interpretation"}  # a fact cannot rest on a model output
            fams = [_families(known[i]) for i in ids]
            single = [f for f in fams if len(f) == 1]
            if (
                len(ids) >= 2
                and len(single) == len(fams)
                and len({next(iter(f)) for f in single}) == 1
            ):
                concerns.append(
                    Concern(
                        "correlated_evidence",
                        "info",
                        f"Several pieces of the same kind of evidence support one claim and "
                        f"should not be read as independent confirmation: {c['text'][:70]}",
                        ids,
                    )
                )
            kept.append(c)
        section["claims"] = kept
    if removed:
        concerns.insert(0, Concern("claims_removed", "warn", f"{removed} claim(s) were removed."))
    return report, concerns


def to_dicts(concerns: list[Concern]) -> list[dict[str, Any]]:
    return [asdict(c) for c in concerns]

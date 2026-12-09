"""Deterministic analysts: they turn stored evidence into plain statements. No model calls.

Every statement carries the ids of the evidence it comes from, and uses only numbers that are in
that evidence. Observed and calculated evidence gives facts; estimates and forecasts give
statements about a model, never about what the market will do.
"""

from dataclasses import dataclass, field
from typing import Any, Literal

Row = dict[str, Any]  # one stored evidence row, as ResearchStore.evidence() returns it


@dataclass(frozen=True)
class Finding:
    topic: Literal["data", "technical", "volume", "structure", "regime", "forecast"]
    text: str
    evidence_ids: list[str]
    kind: Literal["fact", "interpretation"] = "fact"
    direction: Literal["up", "down", "flat", "mixed"] | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def _fmt(x: Any) -> str:
    if isinstance(x, float):
        return f"{x:,.4g}"
    return str(x)


def _scalars(d: Any, limit: int = 6) -> str:
    """A short 'name value' digest of the scalar fields of a summary, one level deep."""
    parts: list[str] = []

    def walk(node: Any, prefix: str) -> None:
        if len(parts) >= limit:
            return
        if isinstance(node, dict):
            for k, v in node.items():
                if k.endswith("_total") or k == "reduced":
                    continue
                walk(v, f"{prefix}{k} ")
        elif isinstance(node, str | int | float) and not isinstance(node, bool):
            parts.append(f"{prefix.strip().replace('_', ' ')} {_fmt(node)}")

    walk(d, "")
    return "; ".join(parts[:limit])


def _by_tool(rows: list[Row], tool: str) -> list[Row]:
    return [r for r in rows if r["tool"] == tool]


def _kind(row: Row) -> Literal["fact", "interpretation"]:
    return "fact" if row["kind"] in {"observed", "calculated"} else "interpretation"


def technical(rows: list[Row]) -> list[Finding]:
    out: list[Finding] = []
    for r in _by_tool(rows, "price_summary"):
        s, sym, tf = r["summary"], r["dataset"].get("symbol", "?"), r["dataset"].get("tf", "?")
        if r["kind"] == "observed":
            out.append(
                Finding(
                    "data",
                    f"{sym} {tf}: the last stored close is {_fmt(s['last_close'])}, in a window "
                    f"of {s['bars']} bars that ranged from {_fmt(s['window_low'])} to "
                    f"{_fmt(s['window_high'])}.",
                    [r["id"]],
                )
            )
        else:
            ret = {k: v for k, v in s.get("returns", {}).items() if v is not None}
            if ret:
                digest = ", ".join(f"{k.split('_')[0]} bars {_fmt(v)}%" for k, v in ret.items())
                first = next(iter(ret.values()))
                last = list(ret.values())[-1]
                out.append(
                    Finding(
                        "technical",
                        f"{sym} {tf}: the close changed {digest}. The largest drop from a "
                        f"running high inside the window was {_fmt(s['max_drawdown_pct'])}%.",
                        [r["id"]],
                        direction="up" if last > 0 else "down" if last < 0 else "flat",
                        extra={"first": first, "last": last},
                    )
                )
    for r in _by_tool(rows, "indicators"):
        for col, v in r["summary"].get("indicators", {}).items():
            latest = v.get("latest")
            if latest is None:
                continue
            out.append(
                Finding(
                    "technical",
                    f"{col.split('.')[0].replace('_', ' ').upper()} {col.split('.')[-1]} is "
                    f"{_fmt(latest)} on the latest bar ({v.get('family', 'unknown')} indicator).",
                    [r["id"]],
                    extra={"family": v.get("family"), "column": col},
                )
            )
    for r in _by_tool(rows, "regimes"):
        cur = r["summary"].get("current")
        if cur:
            out.append(
                Finding(
                    "regime",
                    f"Current regime labels: {_scalars(cur)}.",
                    [r["id"]],
                    kind="interpretation",
                )
            )
    for r in _by_tool(rows, "mtf"):
        out.append(
            Finding("technical", f"Across timeframes: {_scalars(r['summary'], 8)}.", [r["id"]])
        )
    return out


def volume(rows: list[Row]) -> list[Finding]:
    out: list[Finding] = []
    for r in _by_tool(rows, "volume_stats"):
        s = r["summary"]
        br = s.get("breakouts") or {}
        if br:
            out.append(
                Finding(
                    "volume",
                    f"In this window there were {br.get('count_up', 0)} upward and "
                    f"{br.get('count_down', 0)} downward breakouts; {br.get('reversed_up', 0)} "
                    f"upward and {br.get('reversed_down', 0)} downward ones reversed.",
                    [r["id"]],
                )
            )
        ret = s.get("returns") or {}
        if ret.get("count"):
            out.append(
                Finding(
                    "volume",
                    f"Bar returns over {ret['count']} bars: mean {_fmt(ret.get('mean'))}, "
                    f"standard deviation {_fmt(ret.get('stdev'))}.",
                    [r["id"]],
                )
            )
    for r in _by_tool(rows, "levels"):
        levels = r["summary"].get("levels") or []
        if levels:
            text = "; ".join(
                f"{_fmt(lv['price'])} ({lv.get('side', '?')}, {lv.get('touches', '?')} touches)"
                for lv in levels[:4]
            )
            out.append(Finding("structure", f"Detected levels: {text}.", [r["id"]]))
    for r in _by_tool(rows, "patterns"):
        det = r["summary"].get("detections") or []
        out.append(
            Finding(
                "structure",
                f"{r['summary'].get('detections_total', len(det))} pattern detections "
                "in the window."
                if det
                else "No pattern detections in the window.",
                [r["id"]],
            )
        )
    return out


def forecasting(rows: list[Row]) -> tuple[list[Finding], dict[str, Any]]:
    """Findings per model, plus how the models compare (`disagreement`)."""
    fc = _by_tool(rows, "forecast")
    out: list[Finding] = []
    mids: list[tuple[str, float, float, str]] = []  # name, end, change %, evidence id
    for r in fc:
        s = r["summary"]
        end = s["end_step"]
        mid = end.get("p50", end.get("value"))
        change = s.get("median_change_pct")
        band = (
            f" with a 10th to 90th percentile range of {_fmt(end['p10'])} to {_fmt(end['p90'])}"
            if "p10" in end and "p90" in end
            else ""
        )
        out.append(
            Finding(
                "forecast",
                f"{s['model_name']} puts the middle of its {s['horizon_steps']}-step close "
                f"at {_fmt(mid)} (last close {_fmt(s['last_close'])}, a change of "
                f"{_fmt(change)}%){band}. This is a model output and is not calibrated.",
                [r["id"]],
                kind="interpretation",
                direction="up" if (change or 0) > 0 else "down" if (change or 0) < 0 else "flat",
            )
        )
        if mid is not None and change is not None:
            mids.append((s["model_name"], float(mid), float(change), r["id"]))
    info: dict[str, Any] = {"models": len(mids), "evidence_ids": [m[3] for m in mids]}
    if len(mids) >= 2:
        ends = [m[1] for m in mids]
        last = float(fc[0]["summary"]["last_close"])
        spread = (max(ends) - min(ends)) / last * 100 if last else 0.0
        signs = {1 if m[2] > 0 else -1 if m[2] < 0 else 0 for m in mids}
        info.update(spread_pct=round(spread, 3), same_direction=len(signs) == 1)
        out.append(
            Finding(
                "forecast",
                f"The {len(mids)} models' middle values differ by {_fmt(spread)}% of the last "
                f"close, and they {'agree' if len(signs) == 1 else 'do not agree'} on direction.",
                info["evidence_ids"],
                kind="interpretation",
                direction="mixed" if len(signs) > 1 else None,
            )
        )
    for r in _by_tool(rows, "forecast_track_record"):
        found = r["summary"].get("found", 0)
        out.append(
            Finding(
                "forecast",
                f"{found} stored walk-forward score(s) exist for the models; they are not "
                "calibrated and small samples are marked.",
                [r["id"]],
                kind="interpretation",
            )
        )
    return out, info


def analyse(rows: list[Row]) -> tuple[list[Finding], dict[str, Any]]:
    findings = technical(rows) + volume(rows)
    fc, info = forecasting(rows)
    for r in _by_tool(rows, "data_coverage"):
        sets = r["summary"].get("datasets", [])
        findings.append(
            Finding(
                "data",
                f"{len(sets)} stored dataset(s); data issues recorded: "
                f"{_scalars(r['summary'].get('issues', {})) or 'none'}.",
                [r["id"]],
            )
        )
    return findings + fc, info

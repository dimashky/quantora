"""The report: sections that follow the product spec, built from findings and concerns.

The model (when one is used) only writes interpretation claims for a fixed set of sections, from
compact evidence. Everything else (timestamps, sources, versions, what was skipped, limits) is
written here from stored facts. A local template report is the fallback and gives the same
structure with no interpretation.
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from quantora_engine.research.analysts import Finding, Row
from quantora_engine.research.validator import Concern

REPORT_VERSION = "1"
LOCAL_BANNER = (
    "Local report: no AI interpretation. Every statement below comes straight from stored "
    "data and calculations."
)
NOT_YET = "Not available until a later phase. Quantora has no fundamentals or news yet."


class LlmClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    kind: Literal["fact", "interpretation"]
    evidence_ids: list[str]


class LlmReport(BaseModel):
    """What the reasoning model returns. Every field is required."""

    model_config = ConfigDict(extra="forbid")

    executive_summary: list[LlmClaim]
    technical: list[LlmClaim]
    volume: list[LlmClaim]
    patterns: list[LlmClaim]
    forecasts: list[LlmClaim]
    model_agreement: list[LlmClaim]
    contradictory: list[LlmClaim]
    scenarios: list[LlmClaim]
    uncertainty: list[LlmClaim]


REPORT_SYSTEM = (
    "You write a market research report from evidence a program collected. Use only the evidence "
    "given. Every claim must cite evidence ids that appear in the evidence, and kind is fact only "
    "when the claim restates observed or calculated evidence; claims about models, estimates, "
    "regimes or meaning are interpretation. Never give advice and never say what will happen. "
    "Do not use the words buy, sell, target, signal, recommend, guarantee, will, or going to. "
    "Say plainly when evidence conflicts or is missing. Keep each claim to one or two sentences."
)

# (key, title, source of its claims)
SECTIONS: list[tuple[str, str]] = [
    ("executive_summary", "Executive summary"),
    ("market_data", "Market data timestamp"),
    ("technical", "Technical analysis"),
    ("volume", "Volume analysis"),
    ("patterns", "Historical pattern observations"),
    ("forecasts", "Forecasting model results"),
    ("model_agreement", "Model agreement and disagreement"),
    ("fundamentals", "Fundamental analysis"),
    ("news", "News and sentiment"),
    ("supporting", "Supporting evidence"),
    ("contradictory", "Contradictory evidence"),
    ("scenarios", "Alternative scenarios"),
    ("uncertainty", "Uncertainty and limitations"),
    ("sources", "Data sources"),
    ("versions", "Model versions and analysis settings"),
]


def _claim(f: Finding) -> dict[str, Any]:
    return {"text": f.text, "kind": f.kind, "evidence_ids": f.evidence_ids}


def _empty(key: str, title: str) -> dict[str, Any]:
    return {"key": key, "title": title, "claims": [], "note": ""}


def base_sections() -> dict[str, dict[str, Any]]:
    out = {k: _empty(k, t) for k, t in SECTIONS}
    out["fundamentals"]["note"] = NOT_YET
    out["news"]["note"] = NOT_YET
    return out


def template_sections(
    findings: list[Finding], concerns: list[Concern]
) -> dict[str, dict[str, Any]]:
    """The no-AI report: findings placed in their sections as facts or model outputs."""
    s = base_sections()
    place = {
        "data": "market_data",
        "technical": "technical",
        "regime": "technical",
        "volume": "volume",
        "structure": "patterns",
        "forecast": "forecasts",
    }
    for f in findings:
        key = place[f.topic]
        if f.topic == "forecast" and "agree" in f.text and "models' middle" in f.text:
            key = "model_agreement"
        s[key]["claims"].append(_claim(f))
    s["executive_summary"]["claims"] = [_claim(f) for f in findings[:3]]
    s["contradictory"]["claims"] = []
    for c in concerns:
        if c.code in {"model_disagreement"}:
            s["contradictory"]["claims"].append(
                {"text": c.text, "kind": "interpretation", "evidence_ids": c.evidence_ids or []}
            )
    for key in ("technical", "volume", "patterns", "forecasts"):
        if not s[key]["claims"]:
            s[key]["note"] = "Nothing was calculated for this section in this run."
    return s


def llm_sections(model_out: LlmReport) -> dict[str, dict[str, Any]]:
    s = base_sections()
    for key in LlmReport.model_fields:
        s[key]["claims"] = [c.model_dump() for c in getattr(model_out, key)]
    return s


def finish(
    sections: dict[str, dict[str, Any]],
    *,
    mode: Literal["ai", "local"],
    plan: dict[str, Any],
    rows: list[Row],
    concerns: list[Concern],
    skipped: list[str],
    settings: dict[str, Any],
    as_of_ms: int,
    notes: list[str],
) -> dict[str, Any]:
    """Fill the sections the code owns: timestamp, evidence list, limits, sources, versions."""
    s = sections
    s["market_data"]["note"] = (
        f"Market data as of {as_of_ms} (epoch milliseconds, UTC)."
        if as_of_ms
        else "No market data was read."
    )
    s["supporting"]["claims"] = [
        {
            "text": f"{r['id']}: {r['tool'].replace('_', ' ')} ({r['kind'].replace('_', ' ')})",
            "kind": "fact",
            "evidence_ids": [r["id"]],
        }
        for r in rows
    ]
    s["uncertainty"]["claims"] += [
        {"text": c.text, "kind": "fact", "evidence_ids": c.evidence_ids}
        for c in concerns
        if c.evidence_ids and c.code != "claims_removed"
    ]
    s["uncertainty"]["note"] = " ".join(
        [c.text for c in concerns if not c.evidence_ids] + skipped + notes
    ).strip()
    datasets = sorted(
        {
            (
                str(r["dataset"].get("symbol")),
                str(r["dataset"].get("tf")),
                str(r["dataset"].get("source")),
            )
            for r in rows
            if r["dataset"].get("tf") and r["dataset"].get("source")
        }
    )
    s["sources"]["note"] = "; ".join(f"{a} {b} from {c}" for a, b, c in datasets) or "None."
    s["versions"]["note"] = f"Report format {REPORT_VERSION}. " + "; ".join(
        f"{k}: {v}" for k, v in settings.items()
    )
    return {
        "version": REPORT_VERSION,
        "mode": mode,
        "banner": LOCAL_BANNER if mode == "local" else "",
        "plan": plan,
        "as_of_ms": as_of_ms,
        "sections": [s[k] for k, _ in SECTIONS],
        "skipped": skipped,
        "concerns": [
            {"code": c.code, "severity": c.severity, "text": c.text, "evidence_ids": c.evidence_ids}
            for c in concerns
        ],
    }


def render_markdown(report: dict[str, Any], question: str, evidence: list[Row]) -> str:
    lines = [f"# {question.strip()[:160]}", ""]
    if report["banner"]:
        lines += [f"> {report['banner']}", ""]
    for sec in report["sections"]:
        lines.append(f"## {sec['title']}")
        if sec["note"]:
            lines.append(sec["note"])
        for c in sec["claims"]:
            tag = "Fact" if c["kind"] == "fact" else "Interpretation"
            refs = f" [{', '.join(c['evidence_ids'])}]" if c["evidence_ids"] else ""
            lines.append(f"- **{tag}.** {c['text']}{refs}")
        lines.append("")
    if report["skipped"]:
        lines += ["## Skipped or reduced", *[f"- {t}" for t in report["skipped"]], ""]
    lines += ["## Evidence"]
    for r in evidence:
        lines.append(f"- **{r['id']}** {r['tool']} ({r['kind']}), as of {r['as_of_ms']}")
    return "\n".join(lines).strip() + "\n"

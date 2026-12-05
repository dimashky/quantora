import json
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel

from quantora_engine.api.deps import Ctx

router = APIRouter(tags=["audit"])


class AuditRow(BaseModel):
    id: int
    ts: int  # epoch milliseconds (UTC)
    kind: str
    action: str
    target: str
    detail: dict[str, Any] | None


@router.get("/audit")
def get_audit(
    ctx: Ctx,
    kind: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[AuditRow]:
    """The audit log, newest first. `kind` filters, e.g. `egress` or `egress_blocked`."""
    rows = ctx.app_db.execute(
        "SELECT id, ts, kind, action, target, detail FROM audit_log "
        "WHERE (? IS NULL OR kind = ?) ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?",
        (kind, kind, limit, offset),
    )
    return [
        AuditRow(
            id=r["id"],
            ts=round(datetime.fromisoformat(r["ts"]).timestamp() * 1000),
            kind=r["kind"],
            action=r["action"],
            target=r["target"],
            detail=json.loads(r["detail"]) if r["detail"] else None,
        )
        for r in rows
    ]

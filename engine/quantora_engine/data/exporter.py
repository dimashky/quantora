"""Export one dataset's raw bars to CSV or Parquet, with a provenance sidecar.

The file is written next to its destination under a temporary name and renamed into place,
so a failed export never leaves a half-written file. Prices are exported as stored (raw,
never split-adjusted). `<dest>.provenance.json` says where the data came from.
"""

import asyncio
import json
import logging
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import duckdb
from pydantic import BaseModel

from quantora_engine import __version__
from quantora_engine.core.errors import EngineError, NotFound
from quantora_engine.store.duckdb import MarketDB
from quantora_engine.tasks.queue import TaskContext, TaskHandler

if TYPE_CHECKING:
    from quantora_engine.context import EngineContext

log = logging.getLogger(__name__)

EXPORT_TASK = "export_bars"
_COLUMNS = "ts, open, high, low, close, volume, turnover, trade_count, vwap, session"
_ISO_TS = "strftime(timezone('UTC', ts), '%Y-%m-%dT%H:%M:%S.%gZ') AS ts"


class ExportSpec(BaseModel):
    instrument_id: int
    tf: str
    source: str | None = None  # the dataset's primary source when omitted
    start: int | None = None  # epoch ms, inclusive
    end: int | None = None
    fmt: Literal["csv", "parquet"] = "csv"
    dest: Path


def _bad_destination(dest: Path, why: str) -> EngineError:
    exc = EngineError(
        "export.bad_destination",
        f"Quantora can't save to '{dest}': {why}",
        "Choose a folder you can write to.",
    )
    exc.status = 422
    return exc


def check_destination(dest: Path) -> None:
    if not dest.is_absolute():
        raise _bad_destination(dest, "the location isn't a full path.")
    if not dest.parent.is_dir():
        raise _bad_destination(dest, "its folder doesn't exist.")
    if not os.access(dest.parent, os.W_OK):
        raise _bad_destination(dest, "its folder isn't writable.")
    if dest.is_dir():
        raise _bad_destination(dest, "that's a folder, not a file name.")


def provenance_path(dest: Path) -> Path:
    return dest.with_suffix(dest.suffix + ".provenance.json")


def _literal(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _where(start: int | None, end: int | None) -> tuple[str, list[Any]]:
    parts = ["instrument_id = ?", "timeframe = ?", "source = ?"]
    extra: list[Any] = []
    if start is not None:
        parts.append("ts >= make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ")
        extra.append(int(start))
    if end is not None:
        parts.append("ts <= make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ")
        extra.append(int(end))
    return " AND ".join(parts), extra


def _ms(value: datetime | None) -> int | None:
    return None if value is None else int(value.timestamp() * 1000)


def _provenance(
    cur: duckdb.DuckDBPyConnection,
    instrument_id: int,
    tf: str,
    source: str,
    window: tuple[int | None, int | None],
    fmt: str,
    rows: int,
) -> dict[str, Any]:
    inst = cur.execute(
        "SELECT symbol, name, asset_class, exchange, provider, provider_symbol, currency "
        "FROM instruments WHERE id = ?",
        [instrument_id],
    ).fetchone()
    cov = cur.execute(
        "SELECT start_ts, end_ts, bar_count, volume_scope, turnover_kind, derived_from, "
        "last_synced_at FROM coverage WHERE instrument_id = ? AND timeframe = ? AND source = ?",
        [instrument_id, tf, source],
    ).fetchone()
    issues = cur.execute(
        "SELECT kind, count(*) FROM data_issues "
        "WHERE instrument_id = ? AND timeframe = ? AND source = ? GROUP BY kind ORDER BY kind",
        [instrument_id, tf, source],
    ).fetchall()
    names = ("symbol", "name", "asset_class", "exchange", "provider", "provider_symbol", "currency")
    return {
        "instrument": {"id": instrument_id, **dict(zip(names, inst or (), strict=False))},
        "timeframe": tf,
        "source": source,
        "format": fmt,
        "prices": "raw",  # never split-adjusted
        "window": {"start": window[0], "end": window[1]},
        "rows": rows,
        "coverage": None
        if cov is None
        else {
            "start_ts": _ms(cov[0]),
            "end_ts": _ms(cov[1]),
            "bar_count": cov[2],
            "volume_scope": cov[3],
            "turnover_kind": cov[4],
            "derived_from": cov[5],
            "last_synced_at": _ms(cov[6]),
        },
        "issue_counts": {str(k): int(n) for k, n in issues},
        "exported_at": datetime.now(UTC).isoformat(),
        "engine_version": __version__,
    }


def export_bars(
    db: MarketDB,
    instrument_id: int,
    tf: str,
    source: str,
    start: int | None,
    end: int | None,
    fmt: Literal["csv", "parquet"],
    dest: Path,
) -> Path:
    """Write the dataset's raw bars (ts ascending) to `dest` and its provenance beside it.

    Returns `dest`. The number of rows is in the provenance file. Blocking: run it in a
    worker thread.
    """
    check_destination(dest)
    where, extra = _where(start, end)
    args: list[Any] = [instrument_id, tf, source, *extra]
    token = uuid.uuid4().hex[:8]
    tmp = dest.parent / f".{dest.name}.{token}.tmp"
    tmp_prov = dest.parent / f".{provenance_path(dest).name}.{token}.tmp"
    try:
        with db.cursor() as cur:
            exists = cur.execute(
                "SELECT 1 FROM coverage WHERE instrument_id = ? AND timeframe = ? AND source = ?",
                args[:3],
            ).fetchone()
            if exists is None:
                raise NotFound(
                    f"There is no {tf} data from {source} for this instrument.",
                    hint="Sync or import that data first.",
                    code="export.no_data",
                )
            columns = _COLUMNS.replace("ts,", _ISO_TS + ",", 1) if fmt == "csv" else _COLUMNS
            options = "FORMAT csv, HEADER" if fmt == "csv" else "FORMAT parquet, COMPRESSION zstd"
            written = cur.execute(
                f"COPY (SELECT {columns} FROM bars WHERE {where} ORDER BY ts) "
                f"TO {_literal(str(tmp))} ({options})",
                args,
            ).fetchone()
            rows = int(written[0]) if written else 0
            info = _provenance(cur, instrument_id, tf, source, (start, end), fmt, rows)
        tmp_prov.write_text(json.dumps(info, indent=2), encoding="utf-8")
        os.replace(tmp_prov, provenance_path(dest))  # first: never new data beside old provenance
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
        tmp_prov.unlink(missing_ok=True)
    return dest


def export_handler(ectx: "EngineContext") -> TaskHandler:
    """The `export_bars` task."""

    async def run(tc: TaskContext, params: dict[str, Any]) -> None:
        spec = ExportSpec.model_validate(params)
        source = spec.source
        if source is None:
            source = await asyncio.to_thread(
                ectx.coverage.primary_source, spec.instrument_id, spec.tf
            )
        if source is None:
            raise NotFound(
                f"There is no {spec.tf} data for this instrument yet.",
                hint="Sync or import some first.",
                code="export.no_data",
            )
        tc.progress(0.1, "Writing the file")
        await asyncio.to_thread(
            export_bars,
            ectx.market_db,
            spec.instrument_id,
            spec.tf,
            source,
            spec.start,
            spec.end,
            spec.fmt,
            spec.dest,
        )
        prov = json.loads(provenance_path(spec.dest).read_text(encoding="utf-8"))
        ectx.app_db.audit(
            "export",
            "run",
            target=spec.dest.name,
            detail={
                "instrument_id": spec.instrument_id,
                "tf": spec.tf,
                "source": source,
                "rows": prov["rows"],
                "format": spec.fmt,
            },
        )
        tc.set_result({"path": str(spec.dest), "rows": prov["rows"], "source": source})

    return run

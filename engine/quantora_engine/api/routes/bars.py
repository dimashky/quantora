"""Bars as an Arrow IPC stream, plus the coverage and data-issue routes behind the Evidence view."""

import io
from typing import Annotated, Any, Literal

import duckdb
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.ipc as ipc
from fastapi import APIRouter, Query, Response
from pydantic import BaseModel

from quantora_engine.api.deps import Ctx
from quantora_engine.context import EngineContext
from quantora_engine.core.errors import EngineError, _FixedCodeError
from quantora_engine.data.bars import BadWindow, read_bars
from quantora_engine.data.coverage import Coverage
from quantora_engine.data.flags import flag_page

router = APIRouter(tags=["bars"])

# Plain `def` routes: FastAPI runs them in its threadpool, so DuckDB never blocks the loop.

ARROW_MEDIA_TYPE = "application/vnd.apache.arrow.stream"
EXPOSED_HEADERS = [
    "X-Source",
    "X-Volume-Scope",
    "X-Evidence-Kind",
    "X-Adjust",
    "X-Has-More-Before",
    "X-Has-More-After",
]
DEFAULT_LIMIT = 5000
MAX_LIMIT = 20_000

Timeframe = Literal["1m", "5m", "15m", "30m", "1h", "4h", "1D", "1W", "1M"]
_DAILY_AND_UP = ("1D", "1W", "1M")
_RTH_ONLY_TFS = ("1h", "4h")  # equity/ETF bars of these are derived from regular hours only

_OUT_SCHEMA = pa.schema(
    [
        pa.field("ts", pa.int64(), nullable=False),
        pa.field("open", pa.float64(), nullable=False),
        pa.field("high", pa.float64(), nullable=False),
        pa.field("low", pa.float64(), nullable=False),
        pa.field("close", pa.float64(), nullable=False),
        pa.field("volume", pa.float64(), nullable=False),
        pa.field("flags", pa.uint8(), nullable=False),
        pa.field("session", pa.dictionary(pa.int8(), pa.string()), nullable=False),
    ]
)


class _Unprocessable(EngineError):
    status = 422


class _NoData(_FixedCodeError):
    status = 404
    default_code = "bars.no_data"


def _ts(arg: str = "?") -> str:
    return f"make_timestamp({arg}::BIGINT * 1000)::TIMESTAMPTZ"


def _flagged(
    ctx: EngineContext,
    page: pa.Table,
    instrument_id: int,
    tf: str,
    source: str,
    sessions: Literal["regular", "all"],
) -> pa.Table:
    """The page as the wire table: epoch-ms ts, `flags` joined in SQL, dictionary `session`."""
    flagged = flag_page(ctx.market_db, page, instrument_id, tf, source, sessions)
    out = flagged.select(_OUT_SCHEMA.names)
    out = out.set_column(0, "ts", out.column("ts").cast(pa.int64()))
    out = out.set_column(
        out.schema.get_field_index("session"),
        _OUT_SCHEMA.field("session"),
        pc.dictionary_encode(out.column("session")).cast(pa.dictionary(pa.int8(), pa.string())),
    )
    return out.cast(_OUT_SCHEMA)


def _has_more(
    cur: duckdb.DuckDBPyConnection, where: str, args: list[Any], ts: int, op: str
) -> bool:
    rows = cur.execute(
        f"SELECT EXISTS (SELECT 1 FROM bars WHERE {where} AND ts {op} {_ts()})", [*args, ts]
    ).fetchall()
    return bool(rows[0][0])


def _ipc_bytes(table: pa.Table) -> bytes:
    sink = io.BytesIO()
    with ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    return sink.getvalue()


@router.get("/bars", response_class=Response, responses={200: {"content": {ARROW_MEDIA_TYPE: {}}}})
def get_bars(
    ctx: Ctx,
    instrument_id: int,
    tf: Timeframe,
    source: str | None = None,
    adjust: Literal["raw", "split"] = "raw",
    sessions: Literal["regular", "all"] | None = None,
    before: int | None = None,
    after: int | None = None,
    start: int | None = None,
    end: int | None = None,
    limit: int = DEFAULT_LIMIT,
) -> Response:
    instrument = ctx.instruments.get(instrument_id)  # 404 for an unknown id
    coverage = ctx.coverage.get(instrument_id)
    if source is None:
        source = next((c.source for c in coverage if c.timeframe == tf and c.is_primary), None)
        if source is None:
            raise _NoData(
                f"There are no {tf} bars for {instrument.symbol} yet.",
                hint="Sync this timeframe or import a file.",
            )

    equity = instrument.asset_class in ("equity", "etf")
    if tf in _DAILY_AND_UP:
        effective: Literal["regular", "all"] = "all"  # one bar per session: nothing to filter
    elif equity and tf in _RTH_ONLY_TFS:
        if sessions == "all":
            raise _Unprocessable(
                "bars.rth_only",
                "Hourly and 4-hour bars for stocks and ETFs cover regular trading hours only.",
                "Extended hours are available on 30m and shorter timeframes.",
            )
        effective = "regular"
    else:
        effective = sessions or ctx.settings_cache.sessions

    try:
        page = read_bars(
            ctx.market_db, instrument_id, tf, source,
            before=before, after=after, start=start, end=end,
            limit=max(1, min(limit, MAX_LIMIT)), sessions=effective, adjust=adjust,
        )  # fmt: skip
    except BadWindow as exc:
        raise _Unprocessable(
            "bars.bad_window", str(exc), "Use only one of before, after, or start with end."
        ) from None

    where = "instrument_id = ? AND timeframe = ? AND source = ?"
    args: list[Any] = [instrument_id, tf, source]
    if effective == "regular":
        where += " AND session IN ('regular', 'na')"

    more_before = more_after = False
    if page.num_rows:
        table = _flagged(ctx, page, instrument_id, tf, source, effective)
        with ctx.market_db.cursor() as cur:
            more_before = _has_more(cur, where, args, int(table.column("ts")[0].as_py()), "<")
            more_after = _has_more(cur, where, args, int(table.column("ts")[-1].as_py()), ">")
    else:
        table = _OUT_SCHEMA.empty_table()
        # No bars in the page: say whether the dataset continues past the requested bound.
        with ctx.market_db.cursor() as cur:
            if after is not None:
                more_before = _has_more(cur, where, args, after, "<=")
            elif before is not None:
                more_after = _has_more(cur, where, args, before, ">=")
            elif start is not None and end is not None:
                more_before = _has_more(cur, where, args, start, "<")
                more_after = _has_more(cur, where, args, end, ">")

    scope = next(
        (c.volume_scope for c in coverage if c.timeframe == tf and c.source == source), "unknown"
    )
    headers = {
        "X-Source": source,
        "X-Volume-Scope": scope,
        "X-Evidence-Kind": "calculated" if source.startswith("derived:") else "observed",
        "X-Adjust": adjust,
        "X-Has-More-Before": "true" if more_before else "false",
        "X-Has-More-After": "true" if more_after else "false",
    }
    return Response(_ipc_bytes(table), media_type=ARROW_MEDIA_TYPE, headers=headers)


# -- coverage ------------------------------------------------------------------------------


class PrimaryChoice(BaseModel):
    tf: str
    source: str


@router.get("/instruments/{instrument_id}/coverage")
def get_coverage(instrument_id: int, ctx: Ctx) -> list[Coverage]:
    ctx.instruments.get(instrument_id)
    return ctx.coverage.get(instrument_id)


class CoverageRow(Coverage):
    symbol: str
    asset_class: str


class CoveragePage(BaseModel):
    items: list[CoverageRow]
    total: int


@router.get("/coverage")
def list_coverage(ctx: Ctx, limit: int = 100, offset: int = 0) -> CoveragePage:
    """Every dataset of every instrument, by symbol. `limit` is clamped to 1-500."""
    pairs, total = ctx.coverage.page(max(1, min(limit, 500)), max(0, offset))
    items = [CoverageRow(**c.model_dump(), symbol=sym, asset_class=ac) for c, sym, ac in pairs]
    return CoveragePage(items=items, total=total)


@router.put("/instruments/{instrument_id}/coverage/primary")
def set_primary(instrument_id: int, body: PrimaryChoice, ctx: Ctx) -> list[Coverage]:
    ctx.instruments.get(instrument_id)
    ctx.coverage.set_primary(instrument_id, body.tf, body.source)
    return ctx.coverage.get(instrument_id)


# -- issues --------------------------------------------------------------------------------


class IssueOut(BaseModel):
    id: int
    instrument_id: int
    timeframe: str
    source: str
    kind: str
    ts_start: int | None  # epoch milliseconds
    ts_end: int | None
    detail: str | None
    detected_at: int


class IssuePage(BaseModel):
    items: list[IssueOut]
    total: int


@router.get("/issues")
def list_issues(
    ctx: Ctx,
    instrument_id: int | None = None,
    tf: str | None = None,
    source: str | None = None,
    kind: str | None = None,
    limit: Annotated[int, Query()] = 100,
    offset: Annotated[int, Query()] = 0,
) -> IssuePage:
    limit = max(1, min(limit, 1000))
    offset = max(0, offset)
    where = ["true"]
    args: list[Any] = []
    for column, value in (
        ("instrument_id", instrument_id),
        ("timeframe", tf),
        ("source", source),
        ("kind", kind),
    ):
        if value is not None:
            where.append(f"{column} = ?")
            args.append(value)
    clause = " AND ".join(where)
    with ctx.market_db.cursor() as cur:
        total = cur.execute(f"SELECT count(*) FROM data_issues WHERE {clause}", args).fetchall()[0][
            0
        ]
        rows = cur.execute(
            f"""SELECT id, instrument_id, timeframe, source, kind, epoch_ms(ts_start),
                       epoch_ms(ts_end), detail, epoch_ms(detected_at)
                FROM data_issues WHERE {clause}
                ORDER BY ts_start DESC NULLS LAST, id DESC LIMIT ? OFFSET ?""",
            [*args, limit, offset],
        ).fetchall()
    items = [
        IssueOut(
            id=r[0],
            instrument_id=r[1],
            timeframe=r[2],
            source=r[3],
            kind=r[4],
            ts_start=r[5],
            ts_end=r[6],
            detail=r[7],
            detected_at=r[8],
        )  # fmt: skip
        for r in rows
    ]
    return IssuePage(items=items, total=int(total))

"""File import: preview, streamed validation into a staging table, then a confirmed commit.

A CSV/TSV/gzipped CSV/Parquet file is read by DuckDB straight into a staging table
(`stg_<taskid>`), never through Python: the mapping is applied, timestamps become UTC and
rows are numbered in timestamp order. Rows whose timestamp or OHLC prices are missing or
unreadable are left out and counted (`rows_rejected`), never dropped silently.

`validate_import` then runs `validate_bars` over the staging table page by page (keyset
paging on the row number, carrying the previous page's tail). The issues go into a side
table, the user reads the report, and `commit_import` merges the staging table page by
page into the dataset `import:<filename>`, records the issues for that source and drops
the staging tables. Providers' datasets are never touched: a dataset is keyed by source.

All DuckDB work runs in worker threads (`asyncio.to_thread`); the session calendar can take
about a second to build, so it is only ever called from them.
"""

import asyncio
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
from pydantic import BaseModel, Field

from quantora_engine.core.errors import EngineError, NotFound
from quantora_engine.data.bars import MergeResult, merge_bars
from quantora_engine.data.calendar import SessionCalendar
from quantora_engine.data.quality import Issue, record_issues, revision_issues, validate_bars
from quantora_engine.resources.manager import ResourceEstimate
from quantora_engine.store.duckdb import MarketDB
from quantora_engine.tasks.queue import TaskContext, TaskHandler

if TYPE_CHECKING:
    from quantora_engine.context import EngineContext

log = logging.getLogger(__name__)

IMPORT_TASK = "import_file"
LARGE_FILE_BYTES = 2 * 2**30
PREVIEW_ROWS = 200
SAMPLE_SIZE = 20_000
TAIL_ROWS = 128  # rows of the previous page validate_bars gets (it needs 101 closes)
ISSUE_SAMPLES = 20
TIMEFRAMES = ("1m", "5m", "15m", "30m", "1h", "4h", "1D", "1W", "1M")
_INTRADAY = frozenset({"1m", "5m", "15m", "30m", "1h", "4h"})
_EQUITY = ("equity", "etf")
_REQUIRED = ("ts", "open", "high", "low", "close")
_OPTIONAL = ("volume", "turnover")
_STAGING_RE = re.compile(r"^stg_[0-9a-z]+$")
_VOLUME_KINDS = ("missing_volume", "zero_volume")

_GUESSES: dict[str, tuple[str, ...]] = {
    "ts": ("time", "timestamp", "date", "datetime", "open_time"),
    "open": ("open", "o"),
    "high": ("high", "h"),
    "low": ("low", "l"),
    "close": ("close", "c"),
    "volume": ("volume", "vol", "v"),
    "turnover": ("amount", "turnover", "quote_volume"),
}

Kind = Literal["csv", "parquet"]


def _error(code: str, message: str, hint: str | None = None, status: int = 422) -> EngineError:
    exc = EngineError(code, message, hint)
    exc.status = status
    return exc


class ImportSpec(BaseModel):
    path: Path
    mapping: dict[str, str]  # target (ts, open, high, low, close, volume, turnover) -> file column
    tz: str = "UTC"  # how naive timestamps in the file are to be read
    ts_unit: Literal["iso", "s", "ms", "us"] = "iso"
    instrument_id: int
    tf: str
    confirm_large: bool = False


class ImportPreview(BaseModel):
    columns: list[str]
    dtypes: list[str]
    rows: list[dict[str, Any]]
    size_bytes: int
    suggested_mapping: dict[str, str]


class ImportReport(BaseModel):
    rows: int  # rows that will be imported
    rows_total: int  # rows in the file
    rows_rejected: int  # no readable timestamp or price: left out, listed here
    start_ts: int | None  # epoch ms
    end_ts: int | None
    issues_by_kind: dict[str, int] = Field(default_factory=dict)
    issue_samples: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    staging_table: str
    source: str


# -- the file ---------------------------------------------------------------


def file_kind(path: Path) -> Kind:
    """The reader a file needs, from its name; anything else is an unsupported format."""
    suffixes = [s.lower() for s in path.suffixes]
    if suffixes[-1:] == [".parquet"]:
        return "parquet"
    if suffixes[-1:] == [".gz"]:
        suffixes = suffixes[:-1]
    if suffixes[-1:] and suffixes[-1] in (".csv", ".tsv", ".txt"):
        return "csv"
    raise _error(
        "import.unsupported_format",
        f"Quantora can't import '{path.name}': only CSV, TSV, text and Parquet files work.",
        hint="Export the data as CSV (optionally gzipped) or Parquet and try again.",
    )


def stat_file(path: Path) -> int:
    """Size in bytes; raises the user-facing errors for a missing or unsupported file."""
    file_kind(path)
    if not path.is_file():
        raise _error(
            "import.file_not_found",
            f"The file '{path.name}' wasn't found.",
            hint="Check that it hasn't been moved or deleted, then choose it again.",
            status=404,
        )
    return path.stat().st_size


def _source_sql(kind: Kind, *, typed: bool) -> str:
    if kind == "parquet":
        return "read_parquet(?)"
    flags = "auto_detect=true, sample_size=20000" + ("" if typed else ", all_varchar=true")
    return f"read_csv(?, {flags})"


def _describe(
    cur: duckdb.DuckDBPyConnection, kind: Kind, path: Path, typed: bool
) -> dict[str, str]:
    try:
        rows = cur.execute(
            f"DESCRIBE SELECT * FROM {_source_sql(kind, typed=typed)}", [str(path)]
        ).fetchall()
    except duckdb.Error as exc:
        raise _unreadable(path, exc) from exc
    return {str(r[0]): str(r[1]) for r in rows}


def _unreadable(path: Path, exc: Exception) -> EngineError:
    detail = str(exc).strip().splitlines()[0] if str(exc).strip() else "unknown problem"
    return _error(
        "import.unreadable",
        f"'{path.name}' couldn't be read as a table of bars: {detail}",
        hint="Check the file is a well-formed CSV or Parquet file with a header row.",
    )


def _jsonable(value: Any) -> Any:
    return value if value is None or isinstance(value, (int, float, bool, str)) else str(value)


def _normalize(name: str) -> str:
    return re.sub(r"[\s\-]+", "_", name.strip().lower())


def suggest_mapping(columns: list[str]) -> dict[str, str]:
    """Guess target <- file column from common names; each column is used at most once."""
    found: dict[str, str] = {}
    taken: set[str] = set()
    for target, names in _GUESSES.items():
        for col in columns:
            if col not in taken and _normalize(col) in names:
                found[target] = col
                taken.add(col)
                break
    return found


def preview_import(db: MarketDB, path: Path) -> ImportPreview:
    """The first 200 rows with detected types and a guessed column mapping."""
    size = stat_file(path)
    kind = file_kind(path)
    with db.cursor() as cur:
        try:
            result = cur.execute(
                f"SELECT * FROM {_source_sql(kind, typed=True)} LIMIT {PREVIEW_ROWS}",
                [str(path)],
            )
            columns = [str(d[0]) for d in result.description]
            dtypes = [str(d[1]) for d in result.description]
            raw = result.fetchall()
        except duckdb.Error as exc:
            raise _unreadable(path, exc) from exc
    rows = [{c: _jsonable(v) for c, v in zip(columns, row, strict=True)} for row in raw]
    return ImportPreview(
        columns=columns,
        dtypes=dtypes,
        rows=rows,
        size_bytes=size,
        suggested_mapping=suggest_mapping(columns),
    )


# -- checking a spec ----------------------------------------------------------


def check_spec(spec: ImportSpec) -> None:
    """Everything that can be checked without reading the file."""
    unknown = sorted(set(spec.mapping) - set(_REQUIRED) - set(_OPTIONAL))
    if unknown:
        raise _error(
            "import.unknown_target",
            f"'{unknown[0]}' isn't something Quantora can import.",
            hint="Map only time, open, high, low, close, volume and turnover.",
        )
    for target in _REQUIRED:
        if not spec.mapping.get(target):
            label = "time" if target == "ts" else target
            raise _error(
                "import.unmapped_column",
                f"No column is chosen for {label}.",
                hint="Pick the file column that holds it, then try again.",
            )
    if spec.tf not in TIMEFRAMES:
        raise _error(
            "import.bad_timeframe",
            f"'{spec.tf}' isn't a timeframe Quantora knows.",
            hint=f"Use one of: {', '.join(TIMEFRAMES)}.",
        )
    try:
        ZoneInfo(spec.tz)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise _error(
            "import.bad_timezone",
            f"'{spec.tz}' isn't a time zone Quantora knows.",
            hint="Use a name such as UTC, America/New_York or Europe/Berlin.",
        ) from exc


def prepare_import(db: MarketDB, spec: ImportSpec) -> int:
    """Check the spec against the file and the library. Returns the file size in bytes.

    Blocking: call it from a worker thread.
    """
    check_spec(spec)
    size = stat_file(spec.path)
    if size > LARGE_FILE_BYTES and not spec.confirm_large:
        raise _error(
            "import.too_large_unconfirmed",
            f"'{spec.path.name}' is {size / 2**30:.1f} GB, which will take a while and a lot "
            "of disk space.",
            hint="Confirm that you want to import a file this large and try again.",
        )
    _asset_class(db, spec.instrument_id)
    with db.cursor() as cur:
        dtypes = _describe(cur, file_kind(spec.path), spec.path, typed=False)
    for target, column in spec.mapping.items():
        if column not in dtypes:
            raise _error(
                "import.unknown_column",
                f"The file has no column named '{column}' (chosen for {target}).",
                hint="Choose the columns again from the file preview.",
            )
    return size


def import_estimate(size_bytes: int) -> ResourceEstimate:
    memory_mb = int(min(1500, max(200, size_bytes / 2**20 * 0.5)))
    return ResourceEstimate(memory_mb=memory_mb, kind="io", priority="background")


def _asset_class(db: MarketDB, instrument_id: int) -> str:
    with db.cursor() as cur:
        row = cur.execute(
            "SELECT asset_class FROM instruments WHERE id = ?", [instrument_id]
        ).fetchone()
    if row is None:
        raise NotFound("That instrument isn't in your library.", code="instruments.not_found")
    return str(row[0])


# -- staging ------------------------------------------------------------------


def staging_name(task_id: str) -> str:
    return "stg_" + re.sub(r"[^0-9a-z]", "", task_id.lower())


def _staging(name: str) -> str:
    if not _STAGING_RE.match(name):
        raise ValueError(f"Not a staging table name: {name!r}")
    return name


def _iss(stg: str) -> str:
    return f"{stg}_iss"


def _ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _num(column: str) -> str:
    return f"TRY_CAST({_ident(column)} AS DOUBLE)"


def _finite(column: str) -> str:
    x = _num(column)
    return f"CASE WHEN isfinite({x}) THEN {x} END"


def _ts_sql(column: str, dtype: str, unit: str) -> str:
    c = _ident(column)
    if unit != "iso":
        scale = {"s": "1e6", "ms": "1e3", "us": "1"}[unit]
        v = _num(column)
        return (
            f"CASE WHEN abs({v}) < 1e17 "
            f"THEN timezone('UTC', make_timestamp(CAST(round({v} * {scale}) AS BIGINT))) END"
        )
    if dtype.startswith("TIMESTAMP WITH TIME ZONE"):
        return c
    if dtype.startswith(("TIMESTAMP", "DATE")):
        return f"CAST({c} AS TIMESTAMPTZ)"  # read in the session zone: spec.tz
    if dtype == "VARCHAR":
        return f"TRY_CAST({c} AS TIMESTAMPTZ)"  # naive text is read in the session zone
    raise _error(
        "import.bad_ts_unit",
        f"The time column '{column}' holds numbers, but the time format is set to text.",
        hint="Choose seconds, milliseconds or microseconds as the time unit.",
    )


def _stage_sql(stg: str, spec: ImportSpec, dtypes: dict[str, str]) -> str:
    m = spec.mapping
    ts = _ts_sql(m["ts"], dtypes[m["ts"]], spec.ts_unit)
    volume = _finite(m["volume"]) if "volume" in m else "NULL::DOUBLE"
    turnover = _finite(m["turnover"]) if "turnover" in m else "NULL::DOUBLE"
    prices = ", ".join(f"{_num(m[t])} AS {t}" for t in ("open", "high", "low", "close"))
    source = _source_sql(file_kind(spec.path), typed=False)
    ok = " AND ".join(
        ["ts IS NOT NULL", "isfinite(ts)"] + [f"isfinite({t})" for t in _REQUIRED[1:]]
    )
    return f"""CREATE TABLE {stg} AS
        SELECT ts, open, high, low, close, volume, turnover,
               row_number() OVER (ORDER BY ts, _src) AS _n
        FROM (
            SELECT date_trunc('millisecond', {ts}) AS ts, {prices},
                   {volume} AS volume, {turnover} AS turnover,
                   row_number() OVER () AS _src
            FROM {source}
        ) WHERE {ok}"""


def _source_dtypes(db: MarketDB, spec: ImportSpec) -> dict[str, str]:
    kind = file_kind(spec.path)
    with db.cursor() as cur:
        return _describe(cur, kind, spec.path, typed=kind == "parquet")


def _stage(db: MarketDB, spec: ImportSpec, stg: str) -> tuple[int, int, int | None, int | None]:
    """Build the staging table. Returns (rows total, rows staged, first ts, last ts)."""
    dtypes = _source_dtypes(db, spec)
    sql = _stage_sql(stg, spec, dtypes)
    kind = file_kind(spec.path)
    path = str(spec.path)

    def work(conn: duckdb.DuckDBPyConnection) -> tuple[int, int, int | None, int | None]:
        zone = spec.tz.replace("'", "''")
        conn.execute(f"SET TimeZone = '{zone}'")  # naive timestamps are read in this zone
        # The cursor is closed after write(), so the zone needs no resetting on failure.
        conn.execute(sql, [path])
        conn.execute("SET TimeZone = 'UTC'")
        conn.execute(
            f"CREATE TABLE {_iss(stg)} (kind VARCHAR, ts_start BIGINT, ts_end BIGINT, "
            "detail VARCHAR)"
        )
        total_row = conn.execute(
            f"SELECT count(*) FROM {_source_sql(kind, typed=False)}", [path]
        ).fetchone()
        row = conn.execute(
            f"SELECT count(*), epoch_ms(min(ts)), epoch_ms(max(ts)) FROM {stg}"
        ).fetchone()
        total = int(total_row[0]) if total_row else 0
        assert row is not None
        return total, int(row[0]), row[1], row[2]

    try:
        return db.write(work)
    except duckdb.Error as exc:
        raise _unreadable(spec.path, exc) from exc


def drop_staging(db: MarketDB, stg: str) -> None:
    stg = _staging(stg)

    def work(conn: duckdb.DuckDBPyConnection) -> None:
        conn.execute(f"DROP TABLE IF EXISTS {_iss(stg)}")
        conn.execute(f"DROP TABLE IF EXISTS {stg}")

    db.write(work)


def drop_orphan_staging(db: MarketDB) -> int:
    """At engine start: staging tables of imports a previous process never finished."""
    with db.cursor() as cur:
        rows = cur.execute(
            "SELECT table_name FROM duckdb_tables() WHERE table_name LIKE 'stg\\_%' ESCAPE '\\'"
        ).fetchall()
    names = [str(r[0]) for r in rows]

    def work(conn: duckdb.DuckDBPyConnection) -> None:
        for name in names:
            conn.execute(f"DROP TABLE IF EXISTS {_ident(name)}")

    if names:
        db.write(work)
        log.info("Dropped %d leftover import staging table(s).", len(names))
    return len(names)


# -- pages --------------------------------------------------------------------


@dataclass(frozen=True)
class _Plan:
    asset_class: str
    tf: str
    tag_sessions: bool  # equity intraday bars are tagged with the session calendar
    volume_mapped: bool

    @property
    def is_equity(self) -> bool:
        return self.asset_class in _EQUITY


def _plan(db: MarketDB, spec: ImportSpec) -> _Plan:
    asset_class = _asset_class(db, spec.instrument_id)
    return _Plan(
        asset_class=asset_class,
        tf=spec.tf,
        tag_sessions=asset_class in _EQUITY and spec.tf in _INTRADAY,
        volume_mapped="volume" in spec.mapping,
    )


def _read_page(db: MarketDB, stg: str, lo: int, hi: int) -> pa.Table:
    with db.cursor() as cur:
        return cur.sql(
            f"SELECT ts, open, high, low, close, volume, turnover FROM {_staging(stg)} "
            "WHERE _n > ? AND _n <= ? ORDER BY _n",
            params=[lo, hi],
        ).to_arrow_table()


def _with_session(page: pa.Table, plan: _Plan) -> pa.Table:
    n = page.num_rows
    if plan.tag_sessions and n:
        ms = page.column("ts").cast(pa.timestamp("ms", tz="UTC")).cast(pa.int64())
        tags = SessionCalendar.get().bar_sessions(np.asarray(ms.to_numpy(), dtype=np.int64))
        session = pa.array(tags, pa.string())
    else:
        session = pa.array(["na"] * n, pa.string())
    return page.append_column("session", session)


def _insert_issues(db: MarketDB, stg: str, issues: list[Issue]) -> None:
    if not issues:
        return
    table = pa.table(
        {
            "kind": [i.kind for i in issues],
            "ts_start": pa.array([i.ts_start for i in issues], pa.int64()),
            "ts_end": pa.array([i.ts_end for i in issues], pa.int64()),
            "detail": [i.detail for i in issues],
        }
    )
    name = _iss(_staging(stg))

    def work(conn: duckdb.DuckDBPyConnection) -> None:
        conn.register("_stg_issues", table)
        try:
            conn.execute(
                f"INSERT INTO {name} SELECT kind, ts_start, ts_end, detail FROM _stg_issues"
            )
        finally:
            conn.unregister("_stg_issues")

    db.write(work)


def _validate_page_job(
    db: MarketDB, plan: _Plan, stg: str, lo: int, hi: int, tail: pa.Table | None
) -> tuple[list[Issue], pa.Table | None]:
    page = _with_session(_read_page(db, stg, lo, hi), plan)
    if page.num_rows == 0:
        return [], tail
    issues = validate_bars(
        page,
        tf=plan.tf,
        asset_class=plan.asset_class,
        calendar=SessionCalendar.get() if plan.is_equity else None,
        prev_tail=tail,
    )
    if not plan.volume_mapped:  # no volume column: one dataset-wide issue is recorded instead
        issues = [i for i in issues if i.kind not in _VOLUME_KINDS]
    if tail is not None and tail.num_rows and page.num_rows:
        # validate_bars only sees duplicates inside one page: catch one split across the edge
        first = int(
            page.column("ts").cast(pa.timestamp("ms", tz="UTC")).cast(pa.int64())[0].as_py()
        )
        last = int(
            tail.column("ts").cast(pa.timestamp("ms", tz="UTC")).cast(pa.int64())[-1].as_py()
        )
        if first == last and not any(
            i.kind == "duplicate_in_source" and i.ts_start == first for i in issues
        ):
            issues.append(
                Issue(
                    "duplicate_in_source",
                    first,
                    first,
                    "The file has more than one bar for this time; the last one was used.",
                )
            )
            issues.sort(key=lambda i: (i.ts_start, i.kind))
    _insert_issues(db, stg, issues)
    new_tail = page.select(["ts", "close"]).slice(max(0, page.num_rows - TAIL_ROWS))
    return issues, new_tail


async def validate_import(
    db: MarketDB, spec: ImportSpec, tc: TaskContext, *, staging: str
) -> ImportReport:
    """Phase 1: stage the file, validate it page by page, return the report."""
    check_spec(spec)
    plan = _plan(db, spec)
    stg = _staging(staging)
    tc.progress(0.02, "Reading the file")
    total, rows, start_ts, end_ts = await asyncio.to_thread(_stage, db, spec, stg)
    if rows == 0:
        raise _error(
            "import.no_valid_rows",
            f"None of the {total} rows in '{spec.path.name}' had a readable time and prices.",
            hint="Check the column choices, the time zone and the time format.",
        )
    counts: dict[str, int] = {}
    samples: list[dict[str, Any]] = []
    tail: pa.Table | None = None
    done = 0
    while done < rows:
        await tc.checkpoint({"phase": "validate", "rows_done": done})
        step = tc.lease.batch_rows
        issues, tail = await asyncio.to_thread(
            _validate_page_job, db, plan, stg, done, done + step, tail
        )
        for issue in issues:
            counts[issue.kind] = counts.get(issue.kind, 0) + 1
            if len(samples) < ISSUE_SAMPLES:
                samples.append(
                    {
                        "kind": issue.kind,
                        "ts_start": issue.ts_start,
                        "ts_end": issue.ts_end,
                        "detail": issue.detail,
                    }
                )
        done = min(done + step, rows)
        tc.progress(0.05 + 0.45 * done / rows, f"Checked {done:,} of {rows:,} rows")
    warnings = []
    if not plan.volume_mapped:
        warnings.append("volume_not_mapped")
    if total > rows:
        warnings.append("rows_rejected")
    return ImportReport(
        rows=rows,
        rows_total=total,
        rows_rejected=total - rows,
        start_ts=start_ts,
        end_ts=end_ts,
        issues_by_kind=counts,
        issue_samples=samples,
        warnings=warnings,
        staging_table=stg,
        source=f"import:{spec.path.name}",
    )


def _commit_page_job(
    db: MarketDB, plan: _Plan, spec: ImportSpec, report: ImportReport, lo: int, hi: int
) -> MergeResult:
    page = _with_session(_read_page(db, report.staging_table, lo, hi), plan)
    if page.num_rows == 0:
        return MergeResult(0, 0, 0, [])
    # Bars store a volume for every row. A missing one is stored as 0 and stays flagged
    # (missing_volume) by the validation issues recorded below.
    idx = page.schema.get_field_index("volume")
    page = page.set_column(idx, "volume", pc.fill_null(page.column("volume"), 0.0))
    result = merge_bars(db, spec.instrument_id, spec.tf, report.source, page)
    record_issues(
        db, spec.instrument_id, spec.tf, report.source, revision_issues(result.revised_ts)
    )
    return result


def _record_staged_issues(db: MarketDB, spec: ImportSpec, report: ImportReport) -> None:
    name = _iss(_staging(report.staging_table))
    offset, chunk = 0, 50_000
    while True:
        with db.cursor() as cur:
            rows = cur.execute(
                f"SELECT kind, ts_start, ts_end, detail FROM {name} "
                "ORDER BY ts_start, kind LIMIT ? OFFSET ?",
                [chunk, offset],
            ).fetchall()
        if not rows:
            return
        issues = [Issue(k, int(a), int(b), str(d)) for k, a, b, d in rows]
        record_issues(db, spec.instrument_id, spec.tf, report.source, issues)
        offset += chunk


async def commit_import(
    db: MarketDB, report: ImportReport, spec: ImportSpec, tc: TaskContext
) -> MergeResult:
    """Phase 2: merge the staging table into `import:<filename>`, page by page."""
    plan = _plan(db, spec)
    inserted = updated = unchanged = 0
    revised: list[int] = []
    done = 0
    while done < report.rows:
        await tc.checkpoint({"phase": "commit", "rows_done": done})
        step = tc.lease.batch_rows
        res = await asyncio.to_thread(_commit_page_job, db, plan, spec, report, done, done + step)
        inserted += res.inserted
        updated += res.updated
        unchanged += res.unchanged
        revised += res.revised_ts
        done = min(done + step, report.rows)
        tc.progress(0.5 + 0.45 * done / report.rows, f"Saved {done:,} of {report.rows:,} rows")
    await asyncio.to_thread(_record_staged_issues, db, spec, report)
    return MergeResult(inserted, updated, unchanged, revised)


# -- the task -----------------------------------------------------------------


def _flag_volume_not_in_file(ectx: "EngineContext", spec: ImportSpec, report: ImportReport) -> None:
    """Zeros stored for a file without volume must not pass for real zeros."""
    assert report.start_ts is not None and report.end_ts is not None
    issue = Issue(
        "missing_volume",
        report.start_ts,
        report.end_ts,
        "The imported file had no volume column, so every bar's volume is stored as 0.",
    )
    record_issues(ectx.market_db, spec.instrument_id, spec.tf, report.source, [issue])
    ectx.coverage.set_notes(spec.instrument_id, spec.tf, report.source, "volume_not_in_file")


def import_handler(ectx: "EngineContext") -> TaskHandler:
    """The `import_file` task: validate, wait for the user's confirmation, then commit."""

    async def run(tc: TaskContext, params: dict[str, Any]) -> None:
        spec = ImportSpec.model_validate(params)
        db = ectx.market_db
        stg = staging_name(tc.task_id)
        try:
            await asyncio.to_thread(drop_staging, db, stg)  # a resumed run starts clean
            report = await validate_import(db, spec, tc, staging=stg)
            await tc.wait_for_confirmation(report.model_dump(mode="json"))
            merge = await commit_import(db, report, spec, tc)
            turnover = "measured" if "turnover" in spec.mapping else "none"
            await asyncio.to_thread(
                ectx.coverage.upsert_from_bars,
                spec.instrument_id,
                spec.tf,
                report.source,
                volume_scope="unknown",
                turnover_kind=turnover,
            )
            if "volume_not_mapped" in report.warnings and report.start_ts is not None:
                await asyncio.to_thread(_flag_volume_not_in_file, ectx, spec, report)
            outcome = {
                "inserted": merge.inserted,
                "updated": merge.updated,
                "unchanged": merge.unchanged,
            }
            ectx.app_db.audit(
                "import",
                "commit",
                target=report.source,
                detail={
                    "instrument_id": spec.instrument_id,
                    "tf": spec.tf,
                    "rows": report.rows,
                    "rows_rejected": report.rows_rejected,
                    **outcome,
                },
            )
            tc.set_result({**report.model_dump(mode="json"), "committed": outcome})
            ectx.bus.publish(
                "data.updated",
                {
                    "instrument_id": spec.instrument_id,
                    "tf": spec.tf,
                    "source": report.source,
                    "start_ts": report.start_ts,
                    "end_ts": report.end_ts,
                },
            )
        finally:
            # On commit, cancel and failure alike. Off the event loop (the writer lock may be
            # held for a while) and shielded because this can run during a cancellation.
            await asyncio.shield(asyncio.to_thread(drop_staging, db, stg))

    return run

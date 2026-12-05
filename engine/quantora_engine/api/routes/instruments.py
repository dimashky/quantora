import asyncio

from fastapi import APIRouter
from pydantic import BaseModel

from quantora_engine.api.deps import Ctx
from quantora_engine.core.errors import EngineError, NotFound
from quantora_engine.data.instruments import Instrument
from quantora_engine.data.symbols import SymbolHit

router = APIRouter(tags=["instruments"])

# Plain `def` routes: FastAPI runs them in its threadpool, so DuckDB never blocks the loop.
# The delete route is async (it waits for the instrument's tasks) and uses worker threads.


class AddInstrument(BaseModel):
    provider: str
    provider_symbol: str


class Deleted(BaseModel):
    deleted: int
    bars_deleted: int


class ConfirmRequired(EngineError):
    status = 409

    def __init__(self, bars: int) -> None:
        super().__init__(
            "instruments.confirm_required",
            f"Removing this instrument also deletes its {bars:,} stored bars.",
            "Send the request again with confirm=true to go ahead.",
        )


@router.get("/instruments")
def list_instruments(ctx: Ctx) -> list[Instrument]:
    return ctx.instruments.list()


@router.get("/instruments/search")
def search_symbols(ctx: Ctx, q: str = "", limit: int = 50) -> list[SymbolHit]:
    return ctx.symbols.search(q, limit)


@router.get("/instruments/{instrument_id}")
def get_instrument(instrument_id: int, ctx: Ctx) -> Instrument:
    return ctx.instruments.get(instrument_id)


class CorporateActionOut(BaseModel):
    ex_date: str  # YYYY-MM-DD
    kind: str
    ratio: float | None
    cash: float | None
    source: str


@router.get("/instruments/{instrument_id}/corporate-actions")
def list_corporate_actions(instrument_id: int, ctx: Ctx) -> list[CorporateActionOut]:
    ctx.instruments.get(instrument_id)  # 404 for an unknown id
    with ctx.market_db.cursor() as cur:
        rows = cur.execute(
            """SELECT ex_date, kind, ratio, cash, source FROM corporate_actions
               WHERE instrument_id = ? ORDER BY ex_date, kind, source""",
            [instrument_id],
        ).fetchall()
    return [
        CorporateActionOut(ex_date=d.isoformat(), kind=k, ratio=r, cash=c, source=s)
        for d, k, r, c, s in rows
    ]


@router.post("/instruments", status_code=201)
def add_instrument(body: AddInstrument, ctx: Ctx) -> Instrument:
    ref = ctx.symbols.get(body.provider, body.provider_symbol)
    if ref is None:
        raise NotFound(
            f"{body.provider_symbol} isn't in the saved symbol list for {body.provider}.",
            hint="Refresh the symbol list, or import a file instead.",
            code="instruments.unknown_symbol",
        )
    return ctx.instruments.add(ref)


@router.delete("/instruments/{instrument_id}")
async def delete_instrument(instrument_id: int, ctx: Ctx, confirm: bool = False) -> Deleted:
    """Stops the instrument's tasks, then deletes it (409 `instruments.busy` if they won't)."""
    await asyncio.to_thread(ctx.instruments.get, instrument_id)  # 404 for an unknown id
    if not confirm:
        raise ConfirmRequired(await asyncio.to_thread(ctx.instruments.bar_count, instrument_id))
    return Deleted(deleted=instrument_id, bars_deleted=await ctx.delete_instrument(instrument_id))

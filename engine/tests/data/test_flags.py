import io

import pyarrow as pa
import pyarrow.ipc as ipc
from fastapi.testclient import TestClient

from quantora_engine.context import EngineContext
from quantora_engine.data.bars import read_bars
from quantora_engine.data.flags import GAP_BIT, KIND_BITS, MISSING_VOLUME_BIT, flag_page
from quantora_engine.data.quality import Issue, record_issues
from tests.api.seed import HOUR, T0, add_instrument, seed_bars


def test_bit_constants() -> None:
    assert GAP_BIT == 1
    assert MISSING_VOLUME_BIT == KIND_BITS["missing_volume"] == 2
    assert len(set(KIND_BITS.values()) | {GAP_BIT}) == len(KIND_BITS) + 1


def test_flag_page_matches_bars_route(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    iid = add_instrument(ctx, "AAPL")
    ts = seed_bars(ctx, iid, "30m", "alpaca", 12, step=HOUR // 2, skip={5})
    hole = T0 + 5 * HOUR // 2
    record_issues(
        ctx.market_db, iid, "30m", "alpaca",
        [
            Issue("gap", hole, hole, "one bar is missing"),
            Issue("missing_volume", ts[1], ts[1], "no volume"),
            Issue("zero_volume", ts[2], ts[3], "no volume"),
            Issue("outlier", ts[2], ts[2], "big move"),
            Issue("duplicate_in_source", ts[9], ts[9], "twice"),
        ],
    )  # fmt: skip
    r = client.get("/bars", params={"instrument_id": iid, "tf": "30m"}, headers=auth)
    wire = ipc.open_stream(io.BytesIO(r.content)).read_all()
    page = read_bars(ctx.market_db, iid, "30m", "alpaca", sessions="all")
    out = flag_page(ctx.market_db, page, iid, "30m", "alpaca")
    assert out.schema.field("flags").type == pa.uint8()
    assert out.schema.names == [*page.schema.names, "flags"]
    assert out.column("flags").to_pylist() == wire.column("flags").to_pylist()
    assert out.column("flags").to_pylist()[:6] == [0, 2, 4 | 16, 4, 0, 1]
    assert out.column("ts").to_pylist() == page.column("ts").to_pylist()
    assert out.column("close").to_pylist() == page.column("close").to_pylist()


def test_flag_page_empty(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "AAPL")
    seed_bars(ctx, iid, "30m", "alpaca", 3, step=HOUR // 2)
    page = read_bars(ctx.market_db, iid, "30m", "alpaca", start=0, end=1)
    assert page.num_rows == 0
    assert flag_page(ctx.market_db, page, iid, "30m", "alpaca").num_rows == 0

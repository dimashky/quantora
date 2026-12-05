import io
from datetime import UTC, datetime
from typing import Any

import pyarrow as pa
import pyarrow.ipc as ipc
import pytest
from fastapi.testclient import TestClient

from quantora_engine.api.routes import bars as bars_route
from quantora_engine.api.routes.bars import ARROW_MEDIA_TYPE, EXPOSED_HEADERS
from quantora_engine.context import EngineContext
from quantora_engine.core.settings import SettingsPatch
from quantora_engine.data.derive import derive_rth
from quantora_engine.data.quality import Issue, record_issues

from .seed import DAY, HOUR, T0, add_instrument, seed_bars


def read(r: Any) -> pa.Table:
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == ARROW_MEDIA_TYPE
    return ipc.open_stream(io.BytesIO(r.content)).read_all()


def get(client: TestClient, auth: dict[str, str], **params: Any) -> Any:
    return client.get("/bars", params=params, headers=auth)


@pytest.fixture
def aapl(ctx: EngineContext) -> int:
    iid = add_instrument(ctx, "AAPL")
    seed_bars(ctx, iid, "30m", "alpaca", 30, step=HOUR // 2)
    return iid


def test_bars_arrow_roundtrip(client: TestClient, auth: dict[str, str], aapl: int) -> None:
    r = get(client, auth, instrument_id=aapl, tf="30m", limit=10)
    t = read(r)
    assert t.schema.names == ["ts", "open", "high", "low", "close", "volume", "flags", "session"]
    assert t.schema.field("ts").type == pa.int64()
    assert t.schema.field("flags").type == pa.uint8()
    assert t.num_rows == 10
    ts = t.column("ts").to_pylist()
    assert ts == sorted(ts)
    assert ts[-1] == T0 + 29 * HOUR // 2  # the latest bar is last
    assert t.column("close").to_pylist()[-1] == 129.0
    assert t.column("session").to_pylist() == ["regular"] * 10
    assert r.headers["x-source"] == "alpaca"
    assert r.headers["x-volume-scope"] == "consolidated"
    assert r.headers["x-evidence-kind"] == "observed"
    assert r.headers["x-adjust"] == "raw"
    assert r.headers["x-has-more-before"] == "true"
    assert r.headers["x-has-more-after"] == "false"


def test_flags_join(client: TestClient, auth: dict[str, str], ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "AAPL")
    # Index 5 is missing: stored bars 0..4 then 6.., so the hole sits between ts[4] and ts[5].
    ts = seed_bars(ctx, iid, "30m", "alpaca", 12, step=HOUR // 2, skip={5})
    hole = T0 + 5 * HOUR // 2
    record_issues(
        ctx.market_db, iid, "30m", "alpaca",
        [
            Issue("gap", hole, hole, "one bar is missing"),
            Issue("zero_volume", ts[2], ts[3], "no volume"),
            Issue("outlier", ts[2], ts[2], "big move"),
            Issue("revised", ts[8], ts[8], "provider revised it"),
            Issue("duplicate_in_source", ts[9], ts[9], "twice"),
        ],
    )  # fmt: skip
    # An issue of another source must not leak in.
    record_issues(ctx.market_db, iid, "30m", "other", [Issue("ohlc_invalid", ts[0], ts[0], "bad")])
    t = read(get(client, auth, instrument_id=iid, tf="30m"))
    flags = t.column("flags").to_pylist()
    assert flags[5] == 1  # first stored bar after the hole (ts[5] is the bar at index 6)
    assert t.column("ts").to_pylist()[5] == hole + HOUR // 2
    assert flags[2] == 4 | 16
    assert flags[3] == 4
    assert flags[8] == 32  # ts[8] is row 8 (index 5 is missing, so rows run one behind indexes)
    assert flags[0] == 0 and flags[9] == 0  # duplicate_in_source has no bit
    assert sum(1 for f in flags if f) == 4


def test_flags_gap_just_outside_a_before_page(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    iid = add_instrument(ctx, "AAPL")
    ts = seed_bars(ctx, iid, "30m", "alpaca", 12, step=HOUR // 2, skip={5})
    hole = T0 + 5 * HOUR // 2
    record_issues(ctx.market_db, iid, "30m", "alpaca", [Issue("gap", hole, hole, "missing")])
    # Page starts exactly at the bar after the hole: it is still flagged.
    t = read(get(client, auth, instrument_id=iid, tf="30m", after=hole - 1, limit=3))
    assert t.column("flags").to_pylist() == [1, 0, 0]
    t = read(get(client, auth, instrument_id=iid, tf="30m", before=ts[5], limit=3))
    assert t.column("flags").to_pylist() == [0, 0, 0]


def test_rth_only_rule(client: TestClient, auth: dict[str, str], ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "AAPL")
    seed_bars(ctx, iid, "1h", "derived:alpaca:30m", 5)
    r = get(client, auth, instrument_id=iid, tf="1h", sessions="all")
    assert r.status_code == 422
    assert r.json()["code"] == "bars.rth_only"
    assert r.json()["hint"] == "Extended hours are available on 30m and shorter timeframes."
    assert read(get(client, auth, instrument_id=iid, tf="1h", sessions="regular")).num_rows == 5


def test_omitted_sessions_default_for_equity_hourly(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    ctx.update_settings(SettingsPatch(sessions="all"))
    iid = add_instrument(ctx, "AAPL")
    seed_bars(ctx, iid, "1h", "derived:alpaca:30m", 5)
    r = get(client, auth, instrument_id=iid, tf="1h")  # silently "regular", no 422
    assert read(r).num_rows == 5
    # A 30m dataset follows the settings: "all" keeps pre-market bars, "regular" drops them.
    seed_bars(ctx, iid, "30m", "alpaca", 3, session="pre")
    assert read(get(client, auth, instrument_id=iid, tf="30m")).num_rows == 3
    ctx.update_settings(SettingsPatch(sessions="regular"))
    assert read(get(client, auth, instrument_id=iid, tf="30m")).num_rows == 0


def test_derived_source_is_calculated(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    iid = add_instrument(ctx, "AAPL")
    seed_bars(ctx, iid, "1h", "derived:alpaca:30m", 3)
    r = get(client, auth, instrument_id=iid, tf="1h")
    assert r.headers["x-evidence-kind"] == "calculated"
    assert r.headers["x-source"] == "derived:alpaca:30m"


def test_daily_ignores_sessions(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    iid = add_instrument(ctx, "AAPL")
    seed_bars(ctx, iid, "1D", "alpaca", 3, step=DAY)
    assert read(get(client, auth, instrument_id=iid, tf="1D", sessions="all")).num_rows == 3


def test_after_paging_and_has_more(client: TestClient, auth: dict[str, str], aapl: int) -> None:
    first = get(client, auth, instrument_id=aapl, tf="30m", after=T0 - 1, limit=10)
    t = read(first)
    assert t.column("ts").to_pylist()[0] == T0
    assert first.headers["x-has-more-before"] == "false"
    assert first.headers["x-has-more-after"] == "true"
    last = t.column("ts").to_pylist()[-1]
    r = get(client, auth, instrument_id=aapl, tf="30m", after=last, limit=100)
    t2 = read(r)
    assert t2.num_rows == 20
    assert t2.column("ts").to_pylist()[0] == last + HOUR // 2
    assert r.headers["x-has-more-after"] == "false"
    assert r.headers["x-has-more-before"] == "true"


def test_start_end_window(client: TestClient, auth: dict[str, str], aapl: int) -> None:
    half = HOUR // 2
    r = get(client, auth, instrument_id=aapl, tf="30m", start=T0 + 2 * half, end=T0 + 5 * half)
    assert read(r).column("ts").to_pylist() == [T0 + i * half for i in (2, 3, 4, 5)]
    assert r.headers["x-has-more-before"] == "true"
    assert r.headers["x-has-more-after"] == "true"


def test_empty_result_is_a_valid_stream(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    r = get(client, auth, instrument_id=aapl, tf="30m", after=T0 + 10 * DAY)
    t = read(r)
    assert t.num_rows == 0
    assert t.schema.names[0] == "ts" and t.schema.names[-2:] == ["flags", "session"]
    # Empty because nothing is newer than the request bound; older bars still exist.
    assert r.headers["x-has-more-before"] == "true"
    assert r.headers["x-has-more-after"] == "false"


def test_empty_page_has_more_follows_the_request_bound(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    def flags(**params: int) -> tuple[str, str]:
        r = get(client, auth, instrument_id=aapl, tf="30m", **params)
        assert read(r).num_rows == 0
        return r.headers["x-has-more-before"], r.headers["x-has-more-after"]

    assert flags(before=T0 - 1) == ("false", "true")
    assert flags(start=T0 - 2 * DAY, end=T0 - DAY) == ("false", "true")
    assert flags(start=T0 + 9 * DAY, end=T0 + 10 * DAY) == ("true", "false")


def test_no_primary_is_404(client: TestClient, auth: dict[str, str], ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "AAPL")
    r = get(client, auth, instrument_id=iid, tf="30m")
    assert r.status_code == 404
    assert r.json()["code"] == "bars.no_data"
    assert r.json()["hint"] == "Sync this timeframe or import a file."


def test_unknown_instrument_is_404(client: TestClient, auth: dict[str, str]) -> None:
    assert get(client, auth, instrument_id=999, tf="30m").status_code == 404


@pytest.mark.parametrize(
    "params",
    [
        {"before": 5, "after": 3},
        {"before": 5, "start": 1, "end": 9},
        {"start": 1},
        {"end": 9},
        {"start": 9, "end": 1},
    ],
)
def test_bad_window_is_422(
    client: TestClient, auth: dict[str, str], aapl: int, params: dict[str, int]
) -> None:
    r = get(client, auth, instrument_id=aapl, tf="30m", **params)
    assert r.status_code == 422
    assert r.json()["code"] == "bars.bad_window"


def test_limit_is_clamped(client: TestClient, auth: dict[str, str], aapl: int) -> None:
    assert read(get(client, auth, instrument_id=aapl, tf="30m", limit=0)).num_rows == 1
    assert read(get(client, auth, instrument_id=aapl, tf="30m", limit=10**9)).num_rows == 30


def test_adjust_split_over_the_api(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    iid = add_instrument(ctx, "AAPL")
    seed_bars(ctx, iid, "1D", "alpaca", 4, step=DAY, t0=1_598_538_600_000)  # 2020-08-27 14:30Z

    def add_split(conn: Any) -> None:
        conn.execute(
            "INSERT INTO corporate_actions VALUES (?, '2020-08-29', 'split', 4.0, NULL, 'alpaca')",
            [iid],
        )

    ctx.market_db.write(add_split)
    raw = read(get(client, auth, instrument_id=iid, tf="1D"))
    adj_r = get(client, auth, instrument_id=iid, tf="1D", adjust="split")
    adj = read(adj_r)
    assert adj_r.headers["x-adjust"] == "split"
    assert raw.column("close").to_pylist() == [100.0, 101.0, 102.0, 103.0]
    assert adj.column("close").to_pylist() == [25.0, 25.25, 102.0, 103.0]
    assert adj.column("volume").to_pylist() == [4000.0, 4000.0, 1000.0, 1000.0]


def test_cors_exposes_bar_headers(client: TestClient, auth: dict[str, str], aapl: int) -> None:
    r = client.get(
        "/bars",
        params={"instrument_id": aapl, "tf": "30m", "limit": 1},
        headers={**auth, "Origin": "tauri://localhost"},
    )
    assert r.status_code == 200
    exposed = {h.strip().lower() for h in r.headers["access-control-expose-headers"].split(",")}
    assert {h.lower() for h in EXPOSED_HEADERS} <= exposed
    assert {"x-source", "x-has-more-before", "x-has-more-after", "x-volume-scope"} <= exposed


def test_bars_require_token(client: TestClient, aapl: int) -> None:
    assert client.get("/bars", params={"instrument_id": aapl, "tf": "30m"}).status_code == 401


def test_coverage_routes(client: TestClient, auth: dict[str, str], ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "AAPL")
    seed_bars(ctx, iid, "1D", "alpaca", 3, step=DAY)
    seed_bars(ctx, iid, "1D", "csv:import", 2, step=DAY)
    r = client.get(f"/instruments/{iid}/coverage", headers=auth)
    assert r.status_code == 200
    rows = {c["source"]: c for c in r.json()}
    assert rows["alpaca"]["is_primary"] and not rows["csv:import"]["is_primary"]
    assert rows["alpaca"]["bar_count"] == 3 and rows["alpaca"]["start_ts"] == T0

    r = client.put(
        f"/instruments/{iid}/coverage/primary",
        json={"tf": "1D", "source": "csv:import"},
        headers=auth,
    )
    assert r.status_code == 200
    assert {c["source"] for c in r.json() if c["is_primary"]} == {"csv:import"}
    # With no source given, bars now come from the new primary.
    assert get(client, auth, instrument_id=iid, tf="1D").headers["x-source"] == "csv:import"

    r = client.put(
        f"/instruments/{iid}/coverage/primary", json={"tf": "1D", "source": "nope"}, headers=auth
    )
    assert r.status_code == 404
    assert client.get("/instruments/999/coverage", headers=auth).status_code == 404
    r = client.put(
        "/instruments/999/coverage/primary", json={"tf": "1D", "source": "a"}, headers=auth
    )
    assert r.status_code == 404


def test_issues_route(client: TestClient, auth: dict[str, str], ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "AAPL")
    other = add_instrument(ctx, "MSFT")
    record_issues(
        ctx.market_db, iid, "1D", "alpaca",
        [Issue("outlier", T0 + i * DAY, T0 + i * DAY, f"jump {i}") for i in range(5)]
        + [Issue("gap", T0 + 9 * DAY, T0 + 9 * DAY, "hole")],
    )  # fmt: skip
    record_issues(ctx.market_db, iid, "30m", "csv", [Issue("zero_volume", T0, T0, "z")])
    record_issues(ctx.market_db, other, "1D", "alpaca", [Issue("outlier", T0, T0, "x")])

    r = client.get("/issues", params={"instrument_id": iid, "limit": 4}, headers=auth)
    body = r.json()
    assert body["total"] == 7
    assert [i["ts_start"] for i in body["items"]][:2] == [
        T0 + 9 * DAY,
        T0 + 4 * DAY,
    ]  # newest first
    assert set(body["items"][0]) == {
        "id", "instrument_id", "timeframe", "source", "kind", "ts_start", "ts_end", "detail",
        "detected_at",
    }  # fmt: skip
    assert {i["instrument_id"] for i in body["items"]} == {iid}
    assert isinstance(body["items"][0]["detected_at"], int)

    page2 = client.get(
        "/issues", params={"instrument_id": iid, "limit": 4, "offset": 4}, headers=auth
    )
    assert len(page2.json()["items"]) == 3
    assert not {i["id"] for i in body["items"]} & {i["id"] for i in page2.json()["items"]}

    r = client.get(
        "/issues", params={"instrument_id": iid, "tf": "1D", "kind": "outlier"}, headers=auth
    )
    assert r.json()["total"] == 5
    r = client.get("/issues", params={"instrument_id": iid, "source": "csv"}, headers=auth)
    assert [i["kind"] for i in r.json()["items"]] == ["zero_volume"]
    r = client.get("/issues", params={"instrument_id": iid, "limit": 99999}, headers=auth)
    assert r.json()["total"] == 7 and len(r.json()["items"]) == 7


def test_ms_timestamps_are_utc() -> None:
    assert T0 == int(datetime(2023, 11, 14, 22, 13, 20, tzinfo=UTC).timestamp() * 1000)


def test_data_errors_are_not_reported_as_bad_window(
    client: TestClient, auth: dict[str, str], aapl: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any, **__: Any) -> pa.Table:
        raise pa.ArrowInvalid("cannot cast column")  # a ValueError subclass

    monkeypatch.setattr(bars_route, "read_bars", broken)
    r = get(client, auth, instrument_id=aapl, tf="30m")
    assert r.status_code == 500  # a server fault, not a 422
    assert r.json()["code"] == "engine.internal"


def test_derived_bars_carry_their_30m_flags(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    iid = add_instrument(ctx, "AAPL")
    open_0930 = int(datetime(2024, 7, 1, 13, 30, tzinfo=UTC).timestamp() * 1000)  # 09:30 NY
    ts = seed_bars(ctx, iid, "30m", "alpaca", 13, step=HOUR // 2, t0=open_0930)
    record_issues(ctx.market_db, iid, "30m", "alpaca", [
        Issue("outlier", ts[1], ts[1], "big move"),         # 10:00 -> the 09:30 1h bar
        Issue("zero_volume", ts[7], ts[7], "no volume"),    # 13:00 -> the 12:30 1h bar
    ])  # fmt: skip
    derive_rth(ctx.market_db, iid, "1h", since_ms=None)
    t = read(get(client, auth, instrument_id=iid, tf="1h", source="derived:alpaca-30m"))
    assert t.column("ts").to_pylist()[0] == open_0930
    assert t.column("flags").to_pylist() == [16, 0, 0, 4, 0, 0, 0]


def test_issues_across_instruments(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    a = add_instrument(ctx, "AAPL")
    b = add_instrument(ctx, "MSFT")
    record_issues(ctx.market_db, a, "1D", "alpaca", [Issue("outlier", T0, T0, "x")])
    record_issues(ctx.market_db, b, "1D", "alpaca", [Issue("gap", T0 + DAY, T0 + DAY, "y")])
    r = client.get("/issues", headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 2
    assert {(i["instrument_id"], i["kind"]) for i in body["items"]} == {(a, "outlier"), (b, "gap")}
    r = client.get("/issues", params={"kind": "gap"}, headers=auth)
    assert [i["instrument_id"] for i in r.json()["items"]] == [b]


def test_coverage_all_instruments_paged(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    a = add_instrument(ctx, "AAPL")
    b = add_instrument(ctx, "BTCUSD", "crypto")
    seed_bars(ctx, a, "1D", "alpaca", 3, step=DAY)
    seed_bars(ctx, a, "30m", "alpaca", 3)
    seed_bars(ctx, b, "1D", "binance", 3, step=DAY, session="na")
    r = client.get("/coverage", headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 3 and len(body["items"]) == 3
    by = {(i["instrument_id"], i["timeframe"]): i for i in body["items"]}
    assert by[(a, "1D")]["symbol"] == "AAPL" and by[(a, "1D")]["asset_class"] == "equity"
    assert by[(b, "1D")]["symbol"] == "BTCUSD" and by[(b, "1D")]["asset_class"] == "crypto"
    assert by[(a, "1D")]["bar_count"] == 3 and isinstance(by[(a, "1D")]["start_ts"], int)

    page1 = client.get("/coverage", params={"limit": 2}, headers=auth).json()
    page2 = client.get("/coverage", params={"limit": 2, "offset": 2}, headers=auth).json()
    assert page1["total"] == page2["total"] == 3
    assert len(page1["items"]) == 2 and len(page2["items"]) == 1
    both = page1["items"] + page2["items"]
    keys = {(i["instrument_id"], i["timeframe"], i["source"]) for i in both}
    assert len(keys) == 3
    assert len(client.get("/coverage", params={"limit": 0}, headers=auth).json()["items"]) == 1
    assert len(client.get("/coverage", params={"limit": 99999}, headers=auth).json()["items"]) == 3

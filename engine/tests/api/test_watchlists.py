from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pyarrow as pa
import pytest
from fastapi.testclient import TestClient

from quantora_engine.context import EngineContext
from quantora_engine.data.bars import merge_bars

from .seed import DAY, T0, add_instrument, seed_bars


def make(client: TestClient, auth: dict[str, str], name: str) -> int:
    r = client.post("/watchlists", json={"name": name}, headers=auth)
    assert r.status_code == 201, r.text
    return int(r.json()["id"])


def lists(client: TestClient, auth: dict[str, str]) -> list[dict[str, Any]]:
    r = client.get("/watchlists", headers=auth)
    assert r.status_code == 200
    body: list[dict[str, Any]] = r.json()
    return body


def test_watchlist_crud_and_order(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    a, b, c = (make(client, auth, n) for n in ("Core", "Crypto", "Ideas"))
    assert [w["name"] for w in lists(client, auth)] == ["Core", "Crypto", "Ideas"]

    r = client.post("/watchlists", json={"name": "  Trimmed  "}, headers=auth)
    assert r.json()["name"] == "Trimmed"
    d = r.json()["id"]
    assert lists(client, auth)[-1]["id"] == d  # appended last

    r = client.patch(f"/watchlists/{b}", json={"name": "Coins"}, headers=auth)
    assert r.status_code == 200 and r.json()["name"] == "Coins"

    r = client.put("/watchlists/order", json=[d, c, b, a], headers=auth)
    assert r.status_code == 204
    assert [w["id"] for w in lists(client, auth)] == [d, c, b, a]

    x, y = add_instrument(ctx, "AAPL"), add_instrument(ctx, "MSFT")
    assert client.put(f"/watchlists/{a}/items", json=[y, x], headers=auth).status_code == 204
    assert [i["symbol"] for i in lists(client, auth)[-1]["items"]] == ["MSFT", "AAPL"]
    assert client.put(f"/watchlists/{a}/items", json=[x], headers=auth).status_code == 204
    assert [i["symbol"] for i in lists(client, auth)[-1]["items"]] == ["AAPL"]

    assert client.delete(f"/watchlists/{a}", headers=auth).status_code == 200
    assert a not in [w["id"] for w in lists(client, auth)]
    rows = ctx.app_db.execute(
        "SELECT count(*) AS n FROM watchlist_items WHERE watchlist_id = ?", (a,)
    )
    assert rows[0]["n"] == 0  # its items went with it
    assert client.delete(f"/watchlists/{a}", headers=auth).status_code == 404
    assert client.patch(f"/watchlists/{a}", json={"name": "z"}, headers=auth).status_code == 404
    assert client.put(f"/watchlists/{a}/items", json=[], headers=auth).status_code == 404


def test_watchlist_stats(client: TestClient, auth: dict[str, str], ctx: EngineContext) -> None:
    wl = make(client, auth, "Core")
    aapl, msft, nodata = (add_instrument(ctx, s) for s in ("AAPL", "MSFT", "NVDA"))
    seed_bars(ctx, aapl, "1D", "alpaca", 3, step=DAY, base=100.0)  # closes 100, 101, 102
    seed_bars(ctx, aapl, "30m", "alpaca", 5, step=1_800_000, t0=T0 + 30 * DAY)  # later, ignored
    # MSFT has only 30m data: its primary dataset with the latest end is used.
    seed_bars(ctx, msft, "30m", "alpaca", 2, step=1_800_000, base=50.0)
    seed_bars(ctx, msft, "1h", "alpaca", 2, step=3_600_000, t0=T0 - DAY, base=10.0)
    ctx.coverage.mark_synced(aapl, "1D", "alpaca")
    assert (
        client.put(f"/watchlists/{wl}/items", json=[aapl, msft, nodata], headers=auth).status_code
        == 204
    )

    items = {i["symbol"]: i for i in lists(client, auth)[0]["items"]}
    a = items["AAPL"]
    assert a["last_close"] == 102.0
    assert a["change_pct"] == pytest.approx((102 / 101 - 1) * 100)
    assert a["last_bar_ts"] == T0 + 2 * DAY
    assert isinstance(a["last_synced_at"], int)
    assert a["name"] == "AAPL Inc." and a["asset_class"] == "equity"

    m = items["MSFT"]
    assert m["last_close"] == 51.0 and m["last_bar_ts"] == T0 + 1_800_000
    assert m["change_pct"] is None  # both bars are on one trading day: no earlier day
    assert m["last_synced_at"] is None

    n = items["NVDA"]
    assert n["last_close"] is None and n["change_pct"] is None
    assert n["last_bar_ts"] is None and n["last_synced_at"] is None


def test_single_bar_has_no_change(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    wl = make(client, auth, "Core")
    iid = add_instrument(ctx, "AAPL")
    seed_bars(ctx, iid, "1D", "alpaca", 1, step=DAY)
    client.put(f"/watchlists/{wl}/items", json=[iid], headers=auth)
    item = lists(client, auth)[0]["items"][0]
    assert item["last_close"] == 100.0 and item["change_pct"] is None


def test_dangling_instrument_is_skipped(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    wl = make(client, auth, "Core")
    keep, gone = add_instrument(ctx, "AAPL"), add_instrument(ctx, "MSFT")
    client.put(f"/watchlists/{wl}/items", json=[gone, keep], headers=auth)
    ctx.instruments.delete(gone)
    assert [i["instrument_id"] for i in lists(client, auth)[0]["items"]] == [keep]


def test_duplicate_name_is_409(client: TestClient, auth: dict[str, str]) -> None:
    make(client, auth, "Core")
    other = make(client, auth, "Other")
    r = client.post("/watchlists", json={"name": " Core "}, headers=auth)
    assert r.status_code == 409 and r.json()["code"] == "watchlists.name_taken"
    r = client.patch(f"/watchlists/{other}", json={"name": "Core"}, headers=auth)
    assert r.status_code == 409 and r.json()["code"] == "watchlists.name_taken"
    assert len(lists(client, auth)) == 2


@pytest.mark.parametrize("name", ["", "   ", "x" * 81])
def test_bad_names_are_422(client: TestClient, auth: dict[str, str], name: str) -> None:
    assert client.post("/watchlists", json={"name": name}, headers=auth).status_code == 422


def test_bad_order_is_422(client: TestClient, auth: dict[str, str]) -> None:
    a, b = make(client, auth, "A"), make(client, auth, "B")
    for body in ([a], [a, a], [a, b, 999], [a, 999]):
        r = client.put("/watchlists/order", json=body, headers=auth)
        assert r.status_code == 422, body
        assert r.json()["code"] == "watchlists.bad_order"
    assert [w["id"] for w in lists(client, auth)] == [a, b]


def test_items_validation(client: TestClient, auth: dict[str, str], ctx: EngineContext) -> None:
    wl = make(client, auth, "Core")
    iid = add_instrument(ctx, "AAPL")
    assert client.put(f"/watchlists/{wl}/items", json=[iid], headers=auth).status_code == 204
    r = client.put(f"/watchlists/{wl}/items", json=[iid, 999], headers=auth)
    assert r.status_code == 404 and r.json()["code"] == "watchlists.unknown_instrument"
    r = client.put(f"/watchlists/{wl}/items", json=[iid, iid], headers=auth)
    assert r.status_code == 422
    # Neither failure changed the stored items.
    assert [i["instrument_id"] for i in lists(client, auth)[0]["items"]] == [iid]


def _ms(*args: int) -> int:
    return int(datetime(*args, tzinfo=UTC).timestamp() * 1000)


def _only_item(client: TestClient, auth: dict[str, str], ctx: EngineContext, iid: int) -> Any:
    wl = make(client, auth, "Core")
    client.put(f"/watchlists/{wl}/items", json=[iid], headers=auth)
    return lists(client, auth)[0]["items"][0]


def test_change_is_against_the_previous_day_for_equity(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    iid = add_instrument(ctx, "AAPL")
    half = 1_800_000
    seed_bars(ctx, iid, "30m", "alpaca", 3, step=half, t0=_ms(2023, 11, 13, 14, 30), base=100.0)
    seed_bars(ctx, iid, "30m", "alpaca", 1, step=half, t0=_ms(2023, 11, 13, 22, 0), base=500.0,
              session="post")  # fmt: skip
    seed_bars(ctx, iid, "30m", "alpaca", 3, step=half, t0=_ms(2023, 11, 14, 14, 30), base=200.0)
    item = _only_item(client, auth, ctx, iid)
    assert item["last_close"] == 202.0
    # Previous day's last REGULAR bar (102), not the post-market bar and not the previous 30m bar.
    assert item["change_pct"] == pytest.approx((202 / 102 - 1) * 100)


def test_change_uses_utc_dates_for_crypto(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    iid = add_instrument(ctx, "BTCUSD", "crypto")
    # 23:30Z, 00:00Z, 00:30Z: three bars on ONE New York date, but two UTC dates.
    seed_bars(ctx, iid, "30m", "binance", 3, step=1_800_000, t0=_ms(2023, 11, 13, 23, 30),
              session="na")  # fmt: skip
    item = _only_item(client, auth, ctx, iid)
    assert item["last_close"] == 102.0
    assert item["change_pct"] == pytest.approx((102 / 100 - 1) * 100)


def test_stats_with_long_history_match_the_unbounded_answer(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    iid = add_instrument(ctx, "AAPL")
    half = 1_800_000
    n = 48 * 40  # 40 days of 30m bars, far longer than the lookback
    t0 = _ms(2023, 10, 2, 14, 30)
    ts = seed_bars(ctx, iid, "30m", "alpaca", n, step=half, t0=t0)
    ny = ZoneInfo("America/New_York")

    def day(t: int) -> object:
        return datetime.fromtimestamp(t / 1000, ny).date()

    last_day = day(ts[-1])
    prev = max(i for i, t in enumerate(ts) if day(t) < last_day)
    item = _only_item(client, auth, ctx, iid)
    assert item["last_close"] == 100.0 + n - 1
    assert item["last_bar_ts"] == ts[-1]
    assert item["change_pct"] == pytest.approx(((100.0 + n - 1) / (100.0 + prev) - 1) * 100)


def test_previous_day_beyond_the_lookback_is_found(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    iid = add_instrument(ctx, "AAPL")
    half = 1_800_000
    # Bars 0..4, then nothing for 30 days, then three bars on a single trading day.
    seed_bars(
        ctx, iid, "30m", "alpaca", 1443, step=half, t0=_ms(2023, 11, 14, 14, 30),
        skip=set(range(5, 1440)),
    )  # fmt: skip
    item = _only_item(client, auth, ctx, iid)
    assert item["last_close"] == 100.0 + 1442
    assert item["change_pct"] == pytest.approx((1542 / 104 - 1) * 100)


def test_stats_fallback_is_bounded(
    client: TestClient,
    auth: dict[str, str],
    ctx: EngineContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from quantora_engine.api.routes import watchlists as wl_route

    iid = add_instrument(ctx, "AAPL")
    # 30 days of 1m bars (one 10-minute burst per day), then a 20-day gap, then the last bar.
    day0 = _ms(2023, 9, 1, 14, 30)
    ts: list[int] = []
    for d in range(30):
        ts += [day0 + d * DAY + m * 60_000 for m in range(10)]
    last = day0 + 50 * DAY
    all_ts = ts + [last]
    closes = {t: 100.0 + i for i, t in enumerate(all_ts)}
    page = pa.table(
        {
            "ts": pa.array(all_ts, pa.int64()).cast(pa.timestamp("ms", tz="UTC")),
            "open": [closes[t] for t in all_ts],
            "high": [closes[t] + 1 for t in all_ts],
            "low": [closes[t] - 1 for t in all_ts],
            "close": [closes[t] for t in all_ts],
            "volume": [1000.0] * len(all_ts),
            "session": ["regular"] * len(all_ts),
        }
    )
    merge_bars(ctx.market_db, iid, "1m", "alpaca", page)
    ctx.coverage.upsert_from_bars(
        iid, "1m", "alpaca", volume_scope="consolidated", turnover_kind="none"
    )

    calls: list[str] = []
    real = wl_route._query_stats

    def spy(cur: object, picks: list[tuple[object, ...]], sql: str = wl_route._STATS_SQL) -> object:
        calls.append(sql)
        return real(cur, picks, sql)  # type: ignore[arg-type]

    monkeypatch.setattr(wl_route, "_query_stats", spy)
    item = _only_item(client, auth, ctx, iid)
    expected_prev = closes[ts[-1]]  # last bar of the latest earlier trading day
    assert item["last_close"] == closes[last]
    assert item["change_pct"] == pytest.approx((closes[last] / expected_prev - 1) * 100)
    assert len(calls) == 2  # windowed query, then ONE bounded fallback (<= 3 with coverage)
    assert "LATERAL" in calls[1] and "LIMIT 1" in calls[1]
    assert str(10**13) not in calls[1]


def _burst_then_gap(
    ctx: EngineContext, iid: int, source: str, session: str, day0: int
) -> tuple[list[int], int, dict[int, float]]:
    """Ten 1m bars a day for 30 days, a 20-day gap, then one last bar."""
    ts: list[int] = []
    for d in range(30):
        ts += [day0 + d * DAY + m * 60_000 for m in range(10)]
    last = day0 + 50 * DAY
    all_ts = ts + [last]
    closes = {t: 100.0 + i for i, t in enumerate(all_ts)}
    page = pa.table(
        {
            "ts": pa.array(all_ts, pa.int64()).cast(pa.timestamp("ms", tz="UTC")),
            "open": [closes[t] for t in all_ts],
            "high": [closes[t] + 1 for t in all_ts],
            "low": [closes[t] - 1 for t in all_ts],
            "close": [closes[t] for t in all_ts],
            "volume": [1000.0] * len(all_ts),
            "session": [session] * len(all_ts),
        }
    )
    merge_bars(ctx.market_db, iid, "1m", source, page)
    ctx.coverage.upsert_from_bars(
        iid, "1m", source, volume_scope="single_venue", turnover_kind="none"
    )
    return ts, last, closes


def test_watchlist_stats_fall_back_to_the_latest_bar_for_crypto_and_bar_mode_instruments(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    """The windowed query finds no earlier date or bar: both modes take the bounded fallback."""
    # Crypto, day mode: the previous UTC date lies 20 days before the 14-day window.
    btc = add_instrument(ctx, "BTCUSD", "crypto")
    ts, last, closes = _burst_then_gap(ctx, btc, "binance", "na", _ms(2023, 9, 1, 0, 0))
    # Bar mode (1D): the previous bar is 400 days back, far outside the 14-day window.
    eth = add_instrument(ctx, "ETHUSD", "crypto")
    seed_bars(ctx, eth, "1D", "binance", 1, step=DAY, t0=_ms(2022, 1, 3, 0, 0), base=50.0,
              session="na", scope="single_venue")  # fmt: skip
    seed_bars(ctx, eth, "1D", "binance", 1, step=DAY, t0=_ms(2023, 2, 6, 0, 0), base=80.0,
              session="na", scope="single_venue")  # fmt: skip
    wl = make(client, auth, "Coins")
    assert client.put(f"/watchlists/{wl}/items", json=[btc, eth], headers=auth).status_code == 204
    by_symbol = {i["symbol"]: i for i in lists(client, auth)[0]["items"]}

    assert by_symbol["BTCUSD"]["last_close"] == closes[last]
    assert by_symbol["BTCUSD"]["last_bar_ts"] == last
    assert by_symbol["BTCUSD"]["change_pct"] == pytest.approx(
        (closes[last] / closes[ts[-1]] - 1) * 100
    )
    assert by_symbol["ETHUSD"]["last_close"] == 80.0
    assert by_symbol["ETHUSD"]["change_pct"] == pytest.approx((80.0 / 50.0 - 1) * 100)


def test_watchlist_items_name_the_timeframe_their_stats_come_from(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    daily = add_instrument(ctx, "AAPL")
    seed_bars(ctx, daily, "1D", "alpaca", 3, step=DAY, t0=_ms(2023, 11, 13, 5, 0), session="na")
    seed_bars(ctx, daily, "1h", "alpaca", 3)
    hourly = add_instrument(ctx, "MSFT")
    seed_bars(ctx, hourly, "1h", "alpaca", 3)
    bare = add_instrument(ctx, "NVDA")
    wl = make(client, auth, "Core")
    ids = [daily, hourly, bare]
    assert client.put(f"/watchlists/{wl}/items", json=ids, headers=auth).status_code == 204
    items = {i["symbol"]: i for i in lists(client, auth)[0]["items"]}
    assert items["AAPL"]["timeframe"] == "1D"  # the primary 1D dataset wins
    assert items["MSFT"]["timeframe"] == "1h"
    assert items["NVDA"]["timeframe"] is None

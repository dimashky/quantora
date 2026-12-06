import pytest

from quantora_engine.analysis.annualise import periods_per_year
from quantora_engine.analysis.errors import BadParams
from quantora_engine.analysis.registry import REGISTRY, Spec, column_names, validate_specs


def one(id_: str, params: dict[str, float] | None = None, tf: str = "1D"):  # type: ignore[no-untyped-def]
    return validate_specs([Spec(id=id_, params=params or {})], tf=tf)[0]


def test_defaults_fill_and_canonical_key() -> None:
    rs = one("sma")
    assert rs.key == "sma(n=50)"
    assert rs.prefix == "sma_50"
    assert rs.params == {"n": 50}
    assert column_names(rs) == ["sma_50.value"]


def test_registry_content() -> None:
    assert set(REGISTRY) == {
        "sma",
        "ema",
        "bbands",
        "rsi",
        "macd",
        "atr",
        "obv",
        "vwap",
        "relvol",
        "relvol_tod",
        "pv_flow",
        "breakout",
        "stoch",
        "willr",
        "roc",
        "cci",
        "cmf",
        "mfi",
        "hv",
        "adx",
        "supertrend",
        "keltner",
        "ad",
        "stochrsi",
        "ichimoku",
        "swing",
    }
    assert one("macd").key == "macd(fast=12,signal=9,slow=26)"
    assert column_names(one("macd")) == [
        "macd_12_26_9.macd",
        "macd_12_26_9.signal",
        "macd_12_26_9.hist",
    ]
    assert column_names(one("obv")) == ["obv.value", "obv.restart"]
    assert column_names(one("bbands")) == [
        "bbands_20_2p0.mid",
        "bbands_20_2p0.upper",
        "bbands_20_2p0.lower",
    ]
    assert one("vwap", tf="1h").key == "vwap()"
    assert one("relvol").params == {"n": 20}


def test_params_order_independent() -> None:
    a = one("bbands", {"k": 2, "n": 20})
    b = one("bbands", {"n": 20, "k": 2.0})
    assert a.key == b.key == "bbands(k=2.0,n=20)"
    assert a.params == b.params


def test_integral_float_accepted_for_int_param() -> None:
    assert one("rsi", {"n": 14.0}).key == "rsi(n=14)"


def test_unknown_id_or_param_rejected() -> None:
    with pytest.raises(BadParams) as e:
        one("zigzag")
    assert e.value.code == "analysis.bad_params"
    assert e.value.status == 422
    assert "zigzag" in e.value.message
    with pytest.raises(BadParams) as e2:
        one("sma", {"period": 5})
    assert e2.value.code == "analysis.bad_params"
    assert "period" in e2.value.message
    assert e2.value.hint


def test_bounds() -> None:
    for n in (1, 1001):
        with pytest.raises(BadParams):
            one("sma", {"n": n})
    one("sma", {"n": 2})
    one("sma", {"n": 1000})
    with pytest.raises(BadParams):
        one("bbands", {"k": 0.05})
    with pytest.raises(BadParams):
        one("bbands", {"k": 10.5})
    one("bbands", {"k": 0.1})
    with pytest.raises(BadParams):
        one("sma", {"n": 14.5})
    with pytest.raises(BadParams):
        one("rsi", {"n": float("nan")})


def test_macd_fast_must_be_below_slow() -> None:
    with pytest.raises(BadParams) as e:
        one("macd", {"fast": 26, "slow": 26})
    assert "fast" in e.value.message
    with pytest.raises(BadParams):
        one("macd", {"fast": 30, "slow": 12})
    one("macd", {"fast": 5, "slow": 6})


def test_more_than_8_specs_rejected() -> None:
    specs = [Spec(id="sma", params={"n": n}) for n in range(2, 11)]
    with pytest.raises(BadParams):
        validate_specs(specs, tf="1D")
    assert len(validate_specs(specs[:8], tf="1D")) == 8


def test_duplicate_spec_rejected() -> None:
    with pytest.raises(BadParams) as e:
        validate_specs([Spec(id="sma"), Spec(id="sma", params={"n": 50})], tf="1D")
    assert "sma" in e.value.message


def test_empty_specs_rejected() -> None:
    with pytest.raises(BadParams):
        validate_specs([], tf="1D")


def test_vwap_refused_above_4h() -> None:
    for tf in ("1D", "1W", "1M"):
        with pytest.raises(BadParams) as e:
            one("vwap", tf=tf)
        assert "intraday" in (e.value.hint or "")
    for tf in ("1m", "1h", "4h"):
        assert one("vwap", tf=tf).id == "vwap"


def test_every_indicator_has_a_cluster() -> None:
    expected = {
        "sma": "trend_following",
        "ema": "trend_following",
        "macd": "trend_following",
        "rsi": "oscillator",
        "bbands": "volatility_band",
        "atr": "volatility_band",
        "obv": "volume_flow",
        "vwap": "volume_flow",
        "relvol": "volume_flow",
        "relvol_tod": "volume_flow",
        "pv_flow": "volume_flow",
        "breakout": "volume_flow",
        "stoch": "oscillator",
        "willr": "oscillator",
        "roc": "oscillator",
        "cci": "oscillator",
        "cmf": "volume_flow",
        "mfi": "volume_flow",
        "hv": "volatility_band",
        "adx": "trend_following",
        "supertrend": "trend_following",
        "keltner": "volatility_band",
        "ad": "volume_flow",
        "stochrsi": "oscillator",
        "ichimoku": "trend_following",
        "swing": "trend_following",
    }
    assert {i: d.cluster for i, d in REGISTRY.items()} == expected


def test_periods_per_year_table() -> None:
    assert periods_per_year("1m", "crypto") == 525_600
    assert periods_per_year("1D", "crypto") == 365
    assert periods_per_year("4h", "crypto") == 365 * 6
    assert periods_per_year("30m", "equity") == 252 * 13 == 3276
    assert periods_per_year("5m", "etf") == 252 * 78
    assert periods_per_year("1h", "equity") == 252 * 7
    assert periods_per_year("1D", "equity") == 252
    assert periods_per_year("1W", "equity") == 52
    assert periods_per_year("1M", "crypto") == 12
    with pytest.raises(ValueError):
        periods_per_year("2h", "crypto")
    with pytest.raises(ValueError):
        periods_per_year("1D", "fx")


def test_recursive_group_c_prefixes_and_outputs() -> None:
    assert one("supertrend").prefix == "supertrend_10_3p0"
    assert one("keltner").prefix == "keltner_20_10_2p0"
    assert one("adx").prefix == "adx_14"
    assert one("ad").prefix == "ad"
    assert column_names(one("supertrend")) == [
        "supertrend_10_3p0.value",
        "supertrend_10_3p0.direction",
    ]
    assert column_names(one("keltner")) == [
        "keltner_20_10_2p0.mid",
        "keltner_20_10_2p0.upper",
        "keltner_20_10_2p0.lower",
    ]
    assert column_names(one("adx")) == ["adx_14.adx", "adx_14.plus_di", "adx_14.minus_di"]
    kinds = {o.name: o.kind for o in REGISTRY["supertrend"].outputs}
    assert kinds == {"value": "float", "direction": "float"}  # -1 must survive the read path
    assert {o.name: o.kind for o in REGISTRY["ad"].outputs}["restart"] == "flag"
    assert REGISTRY["ad"].needs_volume and not REGISTRY["keltner"].needs_volume
    assert all(REGISTRY[i].recursive for i in ("adx", "supertrend", "keltner", "ad"))
    assert one("supertrend", {"mult": 2}).key == "supertrend(mult=2.0,n=10)"
    with pytest.raises(BadParams):
        one("supertrend", {"mult": 0.05})


@pytest.mark.parametrize(
    ("asset_class", "tf", "ok"),
    [("crypto", "1m", False), ("crypto", "5m", True), ("equity", "1m", True), ("etf", "1m", True)],
)
def test_relvol_tod_rejected_when_a_day_holds_over_500_bars(
    asset_class: str, tf: str, ok: bool
) -> None:
    specs = [Spec(id="relvol_tod")]
    if ok:
        assert validate_specs(specs, tf=tf, asset_class=asset_class)
        return
    with pytest.raises(BadParams) as e:
        validate_specs(specs, tf=tf, asset_class=asset_class)
    assert "5m or higher on 24/7 markets" in str(e.value.hint)
    assert "1440 a day" in e.value.message


def test_relvol_tod_n_is_capped_at_60() -> None:
    assert validate_specs([Spec(id="relvol_tod", params={"n": 60})], tf="5m")
    with pytest.raises(BadParams, match="outside the allowed range"):
        validate_specs([Spec(id="relvol_tod", params={"n": 61})], tf="5m")
    n = next(p for p in REGISTRY["relvol_tod"].params if p.name == "n")
    assert (n.min, n.max) == (2, 60)

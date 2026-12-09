from pathlib import Path

import pytest

from quantora_engine.research import store as store_mod
from quantora_engine.research.store import ResearchStore
from quantora_engine.research.types import Evidence
from quantora_engine.store.sqlite import DEFAULT_MIGRATIONS, AppDB


@pytest.fixture
def st(tmp_path: Path) -> ResearchStore:
    ticks = iter(range(1_000_000, 10_000_000))  # each call is a later second: runs order cleanly
    return ResearchStore(
        AppDB.open(tmp_path / "app.db", DEFAULT_MIGRATIONS), clock=lambda: float(next(ticks))
    )


def ev(tool: str = "stats", **params: object) -> Evidence:
    return Evidence(
        "calculated",
        tool,
        dict(params),
        {"instrument_id": 1, "tf": "1D"},
        1000,
        {"x": 1},
        ["gap:2"],
    )


def test_ids_are_short_stable_and_deduplicated(st: ResearchStore) -> None:
    sid = st.create_session("BTC trend")
    rid = st.create_run(sid, "What is the trend?")
    a = st.add_evidence(rid, ev(n=20))
    b = st.add_evidence(rid, ev(n=50))
    again = st.add_evidence(rid, ev(n=20))
    assert (a, b, again) == ("E1", "E2", "E1")
    rows = st.evidence(rid)
    assert [r["id"] for r in rows] == ["E1", "E2"]
    assert rows[0]["quality_flags"] == ["gap:2"] and rows[0]["dataset"]["tf"] == "1D"
    other = st.create_run(sid, "again")
    assert st.add_evidence(other, ev(n=20)) == "E1"  # ids are per run


def test_nan_in_a_summary_is_refused(st: ResearchStore) -> None:
    rid = st.create_run(st.create_session("s"), "q")
    bad = Evidence("calculated", "t", {}, {}, 1, {"v": float("nan")})
    with pytest.raises(ValueError):
        st.add_evidence(rid, bad)


def test_report_roundtrip_and_cascade(st: ResearchStore) -> None:
    sid = st.create_session("s")
    rid = st.create_run(sid, "q")
    st.add_evidence(rid, ev())
    st.save_report(rid, {"a": 1}, "# md", {"concerns": []})
    st.update_run(rid, status="completed", cost_usd_micros=5)
    assert st.report(rid) == {
        "report": {"a": 1},
        "rendered_md": "# md",
        "validator": {"concerns": []},
    }
    assert st.run(rid)["status"] == "completed"  # type: ignore[index]
    assert st.clear() == 1
    assert st.evidence(rid) == [] and st.report(rid) is None and st.sessions() == []
    with pytest.raises(ValueError):
        st.update_run(rid, nope=1)


def test_messages_and_search(st: ResearchStore) -> None:
    sid = st.create_session("Gold outlook")
    st.create_run(sid, "Is volume confirming the breakout?")
    st.add_message(sid, "user", "hello", None)
    assert [m["content"] for m in st.messages(sid)] == ["hello"]
    assert [s["id"] for s in st.sessions("breakout")] == [sid]
    assert [s["id"] for s in st.sessions("GOLD")] == [sid]
    assert st.sessions("100%") == []  # wildcards are literal


def test_retention_keeps_last_runs_and_never_a_running_one(
    st: ResearchStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_mod, "MAX_RUNS", 3)
    sid = st.create_session("s")
    live = st.create_run(sid, "still running")  # the oldest, but never pruned
    ids = []
    for i in range(5):
        rid = st.create_run(sid, f"q{i}")
        st.update_run(rid, status="completed")
        ids.append(rid)
    st.prune()
    kept = [r for r in [live, *ids] if st.run(r) is not None]
    assert kept == [live, ids[2], ids[3], ids[4]]
    assert live in kept and ids[0] not in kept


def test_size_cap_drops_oldest(st: ResearchStore, monkeypatch: pytest.MonkeyPatch) -> None:
    sid = st.create_session("s")
    first = st.create_run(sid, "old")
    st.add_evidence(first, Evidence("observed", "t", {}, {}, 1, {"blob": "x" * 5000}))
    st.update_run(first, status="completed")
    monkeypatch.setattr(store_mod, "MAX_BYTES", 1000)
    second = st.create_run(sid, "new")
    assert st.run(first) is None and st.run(second) is not None

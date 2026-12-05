import io
import json
import threading

import pytest

from quantora_engine.core.control import ControlChannel
from quantora_engine.core.errors import EngineError
from quantora_engine.core.secrets import SecretStore

TOKEN = "tok-" + "a" * 60
SECRET = "SKTESTsecretvalue123"


class Recorder:
    def __init__(self) -> None:
        self.secrets: list[tuple[str, str | None]] = []
        self.shutdowns = 0

    def on_secret(self, name: str, value: str | None) -> None:
        self.secrets.append((name, value))

    def on_shutdown(self) -> None:
        self.shutdowns += 1


def _channel(text: str) -> tuple[ControlChannel, Recorder]:
    rec = Recorder()
    return ControlChannel(io.StringIO(text), rec.on_secret, rec.on_shutdown), rec


def _line(msg: dict[str, object]) -> str:
    return json.dumps(msg) + "\n"


def test_read_init() -> None:
    ch, _ = _channel(
        _line({"type": "init", "token": TOKEN, "secrets": {"alpaca.secret_key": SECRET}})
    )
    init = ch.read_init()
    assert init.token == TOKEN
    assert init.secrets == {"alpaca.secret_key": SECRET}


@pytest.mark.parametrize(
    "text",
    [
        "",  # EOF before init
        "\n",
        "not json\n",
        _line({"type": "shutdown"}),
        _line({"type": "init"}),
        _line({"type": "init", "token": "short", "secrets": {}}),
        _line({"type": "init", "token": TOKEN, "secrets": {"alpaca.secret_key": 5}}),
        _line({"type": "init", "token": TOKEN, "secrets": {}, "extra": SECRET}),
        _line(["init", TOKEN]),  # type: ignore[arg-type]
    ],
)
def test_bad_init_raises_without_echoing_input(text: str) -> None:
    ch, _ = _channel(text)
    with pytest.raises(EngineError) as exc:
        ch.read_init()
    assert exc.value.code == "control.bad_init"
    rendered = str(exc.value) + str(exc.value.to_dict())
    assert TOKEN not in rendered
    assert SECRET not in rendered


def test_run_forever_dispatches_until_shutdown() -> None:
    ch, rec = _channel(
        _line({"type": "secret.update", "name": "alpaca.key_id", "value": "PKID12345678"})
        + "garbage\n"
        + _line({"type": "unknown"})
        + _line({"type": "secret.update", "name": "alpaca.key_id", "value": None})
        + _line({"type": "shutdown"})
        + _line({"type": "secret.update", "name": "alpaca.key_id", "value": "after"})
    )
    ch.run_forever()
    assert rec.secrets == [("alpaca.key_id", "PKID12345678"), ("alpaca.key_id", None)]
    assert rec.shutdowns == 1


def test_eof_calls_shutdown() -> None:
    ch, rec = _channel(_line({"type": "secret.update", "name": "alpaca.key_id", "value": "x"}))
    ch.run_forever()
    assert rec.shutdowns == 1


def test_bad_line_is_logged_without_its_content(caplog: pytest.LogCaptureFixture) -> None:
    ch, rec = _channel(
        _line({"type": "secret.update", "name": "alpaca.key_id", "value": 12345, "x": SECRET})
        + "{not json "
        + SECRET
        + "\n"
    )
    with caplog.at_level("WARNING"):
        ch.run_forever()
    assert rec.secrets == []
    assert caplog.records
    assert SECRET not in caplog.text


def test_start_runs_in_a_daemon_thread() -> None:
    done = threading.Event()
    ch = ControlChannel(io.StringIO(""), lambda n, v: None, done.set)
    t = ch.start()
    assert t.daemon
    assert done.wait(5)
    t.join(5)


def test_secret_store() -> None:
    store = SecretStore()
    assert store.get("alpaca.key_id") is None
    store.set("alpaca.key_id", "PKID12345678")
    store.set("alpaca.secret_key", SECRET)
    assert store.get("alpaca.key_id") == "PKID12345678"
    assert sorted(store.values()) == sorted(["PKID12345678", SECRET])
    store.remove("alpaca.key_id")
    store.remove("alpaca.key_id")  # removing twice is fine
    assert store.values() == [SECRET]


def test_secret_store_rejects_unknown_names() -> None:
    with pytest.raises(ValueError):
        SecretStore().set("openai.key", "x")
    with pytest.raises(ValueError):
        SecretStore().set("alpaca.key_type", "demo")
    SecretStore().set("alpaca.key_type", "live")


def test_undecodable_input_still_shuts_down(caplog: pytest.LogCaptureFixture) -> None:
    raw = (
        _line({"type": "secret.update", "name": "alpaca.key_id", "value": "PKID12345678"}).encode()
        + b"\xff"
        + SECRET.encode()
        + b"\n"
        + _line({"type": "secret.update", "name": "alpaca.key_id", "value": None}).encode()
    )
    rec = Recorder()
    stream = io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8")
    ch = ControlChannel(stream, rec.on_secret, rec.on_shutdown)
    with caplog.at_level("WARNING"):
        ch.run_forever()
    assert rec.shutdowns == 1
    assert SECRET not in caplog.text


def test_failing_callback_still_shuts_down(caplog: pytest.LogCaptureFixture) -> None:
    rec = Recorder()

    def explode(name: str, value: str | None) -> None:
        raise RuntimeError("boom")

    ch = ControlChannel(
        io.StringIO(_line({"type": "secret.update", "name": "alpaca.key_id", "value": "x"})),
        explode,
        rec.on_shutdown,
    )
    with caplog.at_level("ERROR"):
        ch.run_forever()
    assert rec.shutdowns == 1
    assert "Control channel failed" in caplog.text

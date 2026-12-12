import json
import logging
from collections.abc import Callable

from fastapi.testclient import TestClient

from quantora_engine.api.routes import logs
from quantora_engine.core.logging import ENGINE_LOG_NAME
from quantora_engine.core.paths import DataPaths


def _line(message: str) -> bytes:
    entry = {
        "ts": "2026-12-12T10:00:00+00:00",
        "level": "INFO",
        "logger": "quantora.test",
        "msg": message,
    }
    return json.dumps(entry).encode() + b"\n"


def test_logs_requires_auth_and_returns_redacted_entries(
    client: TestClient,
    auth: dict[str, str],
    engine_log: Callable[[Callable[[], list[str]]], Callable[[], str]],
) -> None:
    assert client.get("/logs").status_code == 401
    assert client.get("/logs", headers=auth).json() == {
        "cursor": None,
        "reset": True,
        "entries": [],
    }
    engine_log(lambda: ["test-secret-value"])
    logging.getLogger("test").warning("credential=test-secret-value")
    response = client.get("/logs", headers=auth)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "test-secret-value" not in response.text
    assert response.json()["entries"][0]["msg"] == "credential=***"


def test_cursor_skips_unchanged_rows_and_waits_for_complete_lines(paths: DataPaths) -> None:
    path = paths.logs / ENGINE_LOG_NAME
    new_line = _line("new")
    path.write_bytes(_line("old") + new_line[:-1])
    first = logs._read_logs(paths.logs, None)
    assert [entry.msg for entry in first.entries] == ["old"]
    idle = logs._read_logs(paths.logs, first.cursor)
    assert (idle.reset, idle.entries, idle.cursor) == (False, [], first.cursor)

    with path.open("ab") as file:
        file.write(b"\ninvalid json\n" + _line("newest"))
    delta = logs._read_logs(paths.logs, first.cursor)
    assert not delta.reset
    assert [entry.msg for entry in delta.entries] == ["newest", "new"]
    snapshot = logs._read_logs(paths.logs, None)
    assert snapshot.entries == delta.entries + first.entries


def test_rotation_rebuilds_the_tail_with_stable_ids(paths: DataPaths) -> None:
    path = paths.logs / ENGINE_LOG_NAME
    path.write_bytes(_line("older"))
    first = logs._read_logs(paths.logs, None)
    path.rename(path.with_name(f"{ENGINE_LOG_NAME}.1"))
    path.write_bytes(_line("after rotation"))
    updated = logs._read_logs(paths.logs, first.cursor)
    assert updated.reset
    assert [entry.msg for entry in updated.entries] == ["after rotation", "older"]
    assert updated.entries[1].id == first.entries[0].id


def test_large_tail_is_bounded(paths: DataPaths) -> None:
    path = paths.logs / ENGINE_LOG_NAME
    path.write_bytes(_line("beginning"))
    first = logs._read_logs(paths.logs, None)
    with path.open("ab") as file:
        file.write(_line("ignored " + "x" * logs.READ_LIMIT))
        file.write(_line("event") * (logs.ENTRY_LIMIT + 1))
        file.write(_line("last"))

    recent = logs._read_logs(paths.logs, first.cursor)
    assert recent.reset
    assert len(recent.entries) == logs.ENTRY_LIMIT
    assert recent.entries[0].msg == "last"
    assert recent.entries[-1].msg == "event"
    assert len({entry.id for entry in recent.entries}) == logs.ENTRY_LIMIT

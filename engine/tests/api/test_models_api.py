"""Model routes: token, empty catalog, and plain errors."""

from fastapi.testclient import TestClient

from quantora_engine.models.registry import environment_ready


def test_models_requires_token_and_host(client: TestClient, auth: dict[str, str]) -> None:
    assert client.get("/models").status_code == 401
    denied = client.get("/models", headers={**auth, "host": "evil.example"})
    assert denied.status_code in {401, 403}


def test_get_models_lists_kronos_base(client: TestClient, auth: dict[str, str]) -> None:
    body = client.get("/models", headers=auth).json()
    assert [item["id"] for item in body["models"]] == ["chronos-bolt-small", "kronos-base"]
    item = next(row for row in body["models"] if row["id"] == "kronos-base")
    assert item["state"] == "not_installed"
    assert item["installed"] is False
    assert item["family"] == "kronos"
    assert item["environment_ready"] is environment_ready("kronos")
    assert "weights" in item["missing"]
    for key in (
        "variant",
        "licence",
        "revision",
        "bytes",
        "outputs",
        "channels",
        "uses_volume",
        "max_context",
        "max_horizon",
        "backend",
        "backend_requested",
        "pending_runs",
        "last_used_at",
        "last_peak_mb",
        "last_load_ms",
        "idle_unload_s",
        "error",
        "install_task_id",
    ):
        assert key in item
    assert body["pool"]["budget_mb"] == 3072
    assert body["pool"]["used_mb"] == 0
    assert "slots" in body["pool"] and "resident" in body["pool"]


def test_install_unknown_404(client: TestClient, auth: dict[str, str]) -> None:
    response = client.post("/models/no-such-model/install", headers=auth)
    assert response.status_code == 404
    body = response.json()
    assert body["code"] == "models.unknown"
    assert body["hint"]


def test_strict_json_rejects_extra_field(client: TestClient, auth: dict[str, str]) -> None:
    response = client.post(
        "/models/no-such-model/load",
        headers=auth,
        json={"backend": "cpu", "extra": 1},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "request.invalid"

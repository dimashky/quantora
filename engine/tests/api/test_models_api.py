"""Model routes: token, empty catalog, and plain errors."""

from fastapi.testclient import TestClient


def test_models_requires_token_and_host(client: TestClient, auth: dict[str, str]) -> None:
    assert client.get("/models").status_code == 401
    denied = client.get("/models", headers={**auth, "host": "evil.example"})
    assert denied.status_code in {401, 403}


def test_get_models_lists_kronos_base(client: TestClient, auth: dict[str, str]) -> None:
    body = client.get("/models", headers=auth).json()
    assert [item["id"] for item in body["models"]] == ["kronos-base"]
    assert body["models"][0]["state"] == "not_installed"
    assert body["pool"]["budget_mb"] == 3072
    assert body["pool"]["used_mb"] == 0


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

from uuid import uuid4

from fastapi.testclient import TestClient

from quantora_engine.context import EngineContext

from .seed import T0, add_instrument


def test_manual_drawing_crud_is_scoped(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    instrument = add_instrument(ctx, "AAPL")
    other = add_instrument(ctx, "MSFT")
    collection = f"/instruments/{instrument}/drawings"
    ident = str(uuid4())
    item = f"{collection}/{ident}?tf=1h"
    drawing = {
        "shape": "trend",
        "anchors": [{"ts": T0, "price": 10}, {"ts": T0 + 3600000, "price": 20}],
    }

    for _ in range(2):
        response = client.put(item, headers=auth, json=drawing)
        assert response.status_code == 200
    assert response.json()["color"] == "cyan"
    assert response.json()["label"] == ""
    updated = {**drawing, "color": "purple", "label": "Prior high"}
    labeled = client.put(item, headers=auth, json={**updated, "label": "  Prior high  "})
    assert labeled.json()["label"] == "Prior high"
    assert client.put(item, headers=auth, json={**drawing, "color": "unknown"}).status_code == 422
    for invalid_label in ("two\nlines", "x" * 81):
        assert (
            client.put(item, headers=auth, json={**drawing, "label": invalid_label}).status_code
            == 422
        )
    # An older client can move the drawing without changing its color or label.
    assert client.put(item, headers=auth, json=drawing).json()["color"] == "purple"
    assert client.get(f"{collection}?tf=1h", headers=auth).json() == [{"id": ident, **updated}]
    assert client.put(item, headers=auth, json={**updated, "label": ""}).json()["label"] == ""
    assert client.get(f"{collection}?tf=4h", headers=auth).json() == []
    assert client.get(f"/instruments/{other}/drawings?tf=1h", headers=auth).json() == []
    assert client.put(item, headers=auth, json={"shape": "level", "anchors": []}).status_code == 422
    assert client.put(item, headers=auth, json=drawing).status_code == 200
    assert client.delete(item, headers=auth).status_code == 204
    assert client.delete(item, headers=auth).status_code == 204
    assert client.get(f"{collection}?tf=1h", headers=auth).json() == []
    assert client.put(item, headers=auth, json=drawing).status_code == 200
    ctx.instruments.delete(instrument)
    assert ctx.app_db.execute("SELECT * FROM manual_drawings") == []

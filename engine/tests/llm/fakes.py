"""Scripted Responses API payloads and a wired client, with no network."""

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest

from quantora_engine.core.secrets import SecretStore
from quantora_engine.core.settings import (
    Budget,
    LlmModels,
    LlmPrices,
    ModelPrice,
    Settings,
    TierModels,
)
from quantora_engine.cost.ledger import Ledger
from quantora_engine.cost.manager import CostManager
from quantora_engine.llm.cache import LlmCache
from quantora_engine.llm.client import LlmClient
from quantora_engine.net.gateway import EgressGateway, NetworkMode
from quantora_engine.net.llm_transport import make_llm_client
from quantora_engine.store.sqlite import DEFAULT_MIGRATIONS, AppDB

URL = "https://api.openai.com/v1/responses"
KEY = "sk-test-0123456789"


def usage(inp: int = 100, out: int = 20, cached: int = 40, reasoning: int = 5) -> dict[str, Any]:
    return {
        "input_tokens": inp,
        "output_tokens": out,
        "total_tokens": inp + out,
        "input_tokens_details": {"cached_tokens": cached},
        "output_tokens_details": {"reasoning_tokens": reasoning},
    }


def text_response(text: str, **kw: int) -> dict[str, Any]:
    return {
        "id": "resp_1",
        "object": "response",
        "created_at": 1,
        "status": "completed",
        "model": "m-small",
        "output": [
            {
                "type": "message",
                "id": "msg_1",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            }
        ],
        "usage": usage(**kw),
    }


def tool_response(name: str, args: dict[str, Any]) -> dict[str, Any]:
    body = text_response("")
    body["output"] = [
        {
            "type": "function_call",
            "id": "fc_1",
            "call_id": "call_1",
            "name": name,
            "arguments": json.dumps(args),
            "status": "completed",
        }
    ]
    return body


class Mode:
    def __init__(self, mode: NetworkMode) -> None:
        self.mode = mode

    def __call__(self) -> NetworkMode:
        return self.mode


@dataclass
class Rig:
    client: LlmClient
    gateway: EgressGateway
    db: AppDB
    mode: Mode
    secrets: SecretStore
    cost: CostManager
    settings: Settings
    events: list[int]


def settings(**over: Any) -> Settings:
    base: dict[str, Any] = {
        "llm_models": LlmModels(
            api_key=TierModels(light="m-small", reasoning="m-big"),
            chatgpt=TierModels(light="", reasoning=""),
        ),
        "llm_prices": LlmPrices(
            as_of="2026-12-09",
            models={
                "m-small": ModelPrice(input=1.0, cached_input=0.1, output=4.0),
                "m-big": ModelPrice(input=5.0, cached_input=0.5, output=20.0),
            },
        ),
        "budget": Budget(month_usd=10, day_usd=5, run_usd=1, call_usd=0.5),
    }
    return Settings(**{**base, **over})


@pytest.fixture
async def rig(tmp_path: Path) -> AsyncIterator[Rig]:
    from quantora_engine.net.llm_transport import make_llm_client

    db = AppDB.open(tmp_path / "app.db", DEFAULT_MIGRATIONS)
    mode = Mode(NetworkMode.HYBRID)

    async def no_sleep(_: float) -> None:
        return None

    gateway = EgressGateway(db, mode, sleep=no_sleep)
    http = make_llm_client(gateway)
    secrets = SecretStore()
    secrets.set("openai.api_key", KEY)
    box: dict[str, Settings] = {"s": settings()}
    events: list[int] = []
    cost = CostManager(
        Ledger(db, lambda: __import__("datetime").UTC), lambda: box["s"], lambda: events.append(1)
    )
    client = LlmClient(
        gateway=gateway,
        http_client=http,
        cost=cost,
        cache=LlmCache(db),
        secrets=secrets,
        app_db=db,
        settings_getter=lambda: box["s"],
        mode_getter=mode,
    )
    r = Rig(client, gateway, db, mode, secrets, cost, box["s"], events)
    r._box = box  # type: ignore[attr-defined]
    yield r
    await http.aclose()
    await gateway.aclose()
    db.close()


def use_settings(r: Rig, s: Settings) -> None:
    r._box["s"] = s  # type: ignore[attr-defined]


def rows(db: AppDB, sql: str) -> list[dict[str, Any]]:
    return [dict(x) for x in db.execute(sql)]


__all__ = [
    "URL",
    "KEY",
    "Rig",
    "rig",
    "text_response",
    "tool_response",
    "settings",
    "use_settings",
    "rows",
    "httpx",
    "make_llm_client",
]

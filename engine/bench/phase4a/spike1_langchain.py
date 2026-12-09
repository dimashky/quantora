"""Spike 4A-S1: what does LangChain cost in memory, and does every request go through the gateway?

Run from engine/: uv run python bench/phase4a/spike1_langchain.py
Offline: every call is answered by respx. Writes bench/results/phase4a/spike1_langchain.json.
"""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "bench" / "results" / "phase4a" / "spike1_langchain.json"
GATE_BYTES = 120 * 1024 * 1024


def footprint_child() -> None:
    from quantora_engine.hardware.footprint import phys_footprint

    pid = os.getpid()
    before = phys_footprint(pid) or 0
    import langchain_core  # noqa: F401
    import langchain_openai  # noqa: F401

    after = phys_footprint(pid) or 0
    print(json.dumps({"before": before, "after": after, "delta": after - before}))


def transport_child() -> None:
    import httpx
    import respx
    from langchain_openai import ChatOpenAI
    from pydantic import BaseModel

    from quantora_engine.net.gateway import EgressGateway, NetworkMode
    from quantora_engine.net.llm_transport import make_llm_client
    from quantora_engine.store.sqlite import DEFAULT_MIGRATIONS, AppDB

    class Answer(BaseModel):
        label: str

    def body(text: str) -> dict[str, object]:
        return {
            "id": "resp_1",
            "object": "response",
            "created_at": 1,
            "status": "completed",
            "model": "m",
            "output": [
                {
                    "type": "message",
                    "id": "msg_1",
                    "role": "assistant",
                    "status": "completed",
                    "content": [{"type": "output_text", "text": text, "annotations": []}],
                }
            ],
            "usage": {
                "input_tokens": 12,
                "output_tokens": 5,
                "total_tokens": 17,
                "input_tokens_details": {"cached_tokens": 4},
                "output_tokens_details": {"reasoning_tokens": 2},
            },
        }

    async def main() -> dict[str, object]:
        tmp = Path(tempfile.mkdtemp(prefix="quantora-phase4a-"))
        db = AppDB.open(tmp / "app.db", DEFAULT_MIGRATIONS)
        gw = EgressGateway(db, lambda: NetworkMode.HYBRID)
        client = make_llm_client(gw)
        os.environ["OPENAI_API_KEY"] = "sk-env-canary"
        result: dict[str, object] = {}
        with respx.mock(assert_all_called=False) as mock:
            route = mock.post("https://api.openai.com/v1/responses")
            route.respond(200, json=body('{"label": "ok"}'))
            llm = ChatOpenAI(
                model="m",
                api_key="sk-explicit",  # type: ignore[arg-type]
                http_async_client=client,
                max_retries=0,
                use_responses_api=True,
                store=False,
            )
            structured = llm.with_structured_output(Answer, method="json_schema", strict=True)
            out = await structured.ainvoke("hello")
            sent = route.calls[0].request
            payload = json.loads(sent.content)
            msg = await llm.ainvoke("hello")
            result = {
                "calls": route.call_count,
                "structured": out.model_dump() if isinstance(out, Answer) else str(out),
                "auth_header_is_explicit_key": sent.headers.get("authorization")
                == "Bearer sk-explicit",
                "env_canary_in_request": "sk-env-canary" in sent.headers.get("authorization", ""),
                "store_sent": payload.get("store"),
                "text_format": payload.get("text", {}).get("format", {}).get("type"),
                "strict": payload.get("text", {}).get("format", {}).get("strict"),
                "usage_metadata": dict(msg.usage_metadata or {}),
                "audit_rows": len(db.execute("SELECT 1 FROM audit_log WHERE kind = 'egress'")),
                "unmocked_httpx_used": isinstance(client._transport, httpx.AsyncHTTPTransport),  # noqa: SLF001
            }
        await gw.aclose()
        db.close()
        return result

    print(json.dumps(asyncio.run(main())))


def run(mode: str) -> dict[str, object]:
    env = {**os.environ, "LANGSMITH_TRACING": "false", "LANGCHAIN_TRACING_V2": "false"}
    done = subprocess.run(
        [sys.executable, __file__, mode], capture_output=True, text=True, check=True, env=env
    )
    return dict(json.loads(done.stdout.strip().splitlines()[-1]))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        {"footprint": footprint_child, "transport": transport_child}[sys.argv[1]]()
        sys.exit(0)
    runs = [run("footprint") for _ in range(3)]
    delta = max(int(r["delta"]) for r in runs)  # type: ignore[call-overload]
    result = {
        "gate_bytes": GATE_BYTES,
        "import_delta_bytes_runs": [r["delta"] for r in runs],
        "gate_passed": delta <= GATE_BYTES,
        "transport": run("transport"),
    }
    OUT.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))

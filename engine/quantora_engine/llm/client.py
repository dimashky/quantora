"""One language-model call, start to finish.

Order: route, size cap, mode and credentials, cache, reserve, call, settle, audit.
Every byte leaves through the EgressGateway (the SDK is given a gateway-backed httpx client),
and nothing is sent without a Cost Manager reservation.
"""

import asyncio
import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from quantora_engine.core.errors import EngineError
from quantora_engine.core.secrets import SecretStore
from quantora_engine.core.settings import Settings
from quantora_engine.cost.manager import CostManager
from quantora_engine.cost.prices import Usage
from quantora_engine.llm.backends import backend_for
from quantora_engine.llm.cache import LlmCache, cache_key
from quantora_engine.llm.chatgpt_auth import signed_out
from quantora_engine.llm.errors import (
    LlmAuthFailed,
    LlmCallFailed,
    LlmNeedsHybrid,
    LlmOffline,
    LlmPayloadTooLarge,
    LlmRateLimited,
    LlmRefusedSchema,
)
from quantora_engine.llm.routing import Purpose, model_for, route
from quantora_engine.llm.schemas import LlmResult
from quantora_engine.net.gateway import EgressGateway, NetworkMode
from quantora_engine.store.sqlite import AppDB

if TYPE_CHECKING:
    from langchain_openai import ChatOpenAI

    from quantora_engine.llm.chatgpt_auth import ChatGptAuth

log = logging.getLogger(__name__)

Message = tuple[str, str]  # (role, content)
DEFAULT_MAX_OUTPUT_TOKENS = 1500
CHATGPT_BASE_URL = "https://chatgpt.com/backend-api/codex"
# Errors that mean the ChatGPT sign-in cannot serve a call, so `auto` mode tries the API key.
FALLBACK_CODES = frozenset(
    {
        "llm.chatgpt_signed_out",
        "llm.chatgpt_refresh_failed",
        "llm.auth_failed",
        "llm.rate_limited",  # includes a plan's usage limit
        "llm.model_unknown",
        "provider.rate_limited",  # the gateway exhausted its retries on a 429
        "provider.unavailable",
        "llm.failed",  # the subscription endpoint answered with an error we cannot classify
        "cost.budget_exceeded",  # the request or token caps set here
    }
)


def _unwrap(exc: BaseException) -> EngineError | None:
    """The SDK wraps whatever a transport raises; find the gateway's own error underneath."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        if isinstance(cur, EngineError):
            return cur
        seen.add(id(cur))
        cur = cur.__cause__ or cur.__context__
    return None


def _map_error(exc: Exception) -> EngineError:
    inner = _unwrap(exc)
    if inner is not None:
        return inner
    import openai

    if isinstance(exc, openai.AuthenticationError | openai.PermissionDeniedError):
        return LlmAuthFailed()
    if isinstance(exc, openai.RateLimitError):
        return LlmRateLimited()
    status = getattr(exc, "status_code", None)
    return LlmCallFailed(status if isinstance(status, int) else None)


def _usage(meta: dict[str, Any] | None) -> Usage:
    meta = meta or {}
    return Usage(
        input_tokens=int(meta.get("input_tokens", 0)),
        cached_tokens=int((meta.get("input_token_details") or {}).get("cache_read", 0)),
        output_tokens=int(meta.get("output_tokens", 0)),
        reasoning_tokens=int((meta.get("output_token_details") or {}).get("reasoning", 0)),
    )


class LlmClient:
    def __init__(
        self,
        *,
        gateway: EgressGateway,
        http_client: Any,  # from net.llm_transport (httpx stays inside net/)
        cost: CostManager,
        cache: LlmCache,
        secrets: SecretStore,
        app_db: AppDB,
        settings_getter: Callable[[], Settings],
        mode_getter: Callable[[], NetworkMode],
        chatgpt: "ChatGptAuth | None" = None,
    ) -> None:
        self._gateway = gateway
        self._http = http_client
        self._cost = cost
        self._cache = cache
        self._secrets = secrets
        self._db = app_db
        self._settings = settings_getter
        self._mode = mode_getter
        self._chatgpt = chatgpt

    def available(self) -> tuple[bool, str | None]:
        """Whether a call could be sent now, and the error code if not (for status screens)."""
        chosen = self._settings().llm_backend
        failure: str | None = None
        for name in ("chatgpt", "api_key") if chosen == "auto" else (chosen,):
            try:
                self._precheck(name)
            except EngineError as exc:
                failure = failure or exc.code  # `auto` reports the first choice's reason
                continue
            return True, None
        return False, failure

    def _precheck(self, backend_name: str) -> str:
        mode = self._mode()
        if mode is NetworkMode.OFFLINE:
            raise LlmOffline()
        if mode is NetworkMode.SYNC:
            raise LlmNeedsHybrid()
        backend = backend_for(backend_name)
        return backend.api_key(self._secrets)  # "" for ChatGPT: the token comes from `access()`

    async def call(
        self,
        purpose: Purpose,
        messages: Sequence[Message],
        *,
        schema: type[BaseModel] | None = None,
        tools: Sequence[type[BaseModel]] | None = None,
        research_id: str | None = None,
        max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS,
        schema_version: str = "1",
        datasets: Any = None,
        datasets_valid: Callable[[Any], bool] | None = None,
    ) -> LlmResult:
        """One call. In `auto` mode the ChatGPT sign-in is tried first; when it cannot serve
        the call (signed out, session expired, plan limit, its own caps) the API key is used
        and the result says why (`fell_back_from`). The API key's caps still apply."""
        chosen = self._settings().llm_backend
        order = ("chatgpt", "api_key") if chosen == "auto" else (chosen,)
        first: EngineError | None = None
        for name in order:
            try:
                result = await self._call_one(
                    name,
                    purpose,
                    messages,
                    schema=schema,
                    tools=tools,
                    research_id=research_id,
                    max_output_tokens=max_output_tokens,
                    schema_version=schema_version,
                    datasets=datasets,
                    datasets_valid=datasets_valid,
                )
            except EngineError as exc:
                if first is None and name != order[-1] and exc.code in FALLBACK_CODES:
                    first = exc  # ChatGPT could not serve it: try the API key
                    continue
                if first is not None and exc.code in {"llm.no_credentials", "llm.model_unknown"}:
                    raise first from None  # key not set up: the first reason helps
                raise
            if first is not None:
                return replace(result, fell_back_from=first.message)
            return result
        raise AssertionError("unreachable")  # pragma: no cover

    async def _call_one(
        self,
        backend_name: str,
        purpose: Purpose,
        messages: Sequence[Message],
        *,
        schema: type[BaseModel] | None,
        tools: Sequence[type[BaseModel]] | None,
        research_id: str | None,
        max_output_tokens: int,
        schema_version: str,
        datasets: Any,
        datasets_valid: Callable[[Any], bool] | None,
    ) -> LlmResult:
        settings = self._settings()
        tier = route(purpose)
        model = model_for(settings, backend_name, tier)

        chars = sum(len(role) + len(content) for role, content in messages)
        if chars > settings.llm_max_input_chars:
            raise LlmPayloadTooLarge(chars, settings.llm_max_input_chars)
        api_key = self._precheck(backend_name)

        key = cache_key(
            backend_name,
            model,
            tier,
            {
                "m": [list(m) for m in messages],
                "s": schema.model_json_schema() if schema else None,
                "t": [t.model_json_schema() for t in tools] if tools else None,
                "o": max_output_tokens,
            },
            schema_version,
        )
        hit = self._cache.get(key, datasets_valid)
        if hit is not None:
            self._cost.record_cached(
                backend=backend_name,
                model=model,
                tier=tier,
                purpose=purpose,
                research_id=research_id,
            )
            structured = (
                schema.model_validate(hit["structured"]) if schema and hit["structured"] else None
            )
            return LlmResult(
                structured,
                hit["text"],
                hit["tool_calls"],
                cost_micros=0,
                cached=True,
                model=model,
                tier=tier,
                backend=backend_name,
            )

        account: str | None = None
        if backend_name == "chatgpt":
            if self._chatgpt is None:
                raise signed_out()
            api_key, account = await self._chatgpt.access()  # renews through the gateway

        schema_chars = len(json.dumps(schema.model_json_schema())) if schema else 0
        estimate = self._cost.estimate(backend_name, model, chars + schema_chars, max_output_tokens)
        with self._cost.reserve(
            backend=backend_name,
            model=model,
            tier=tier,
            purpose=purpose,
            estimate=estimate,
            research_id=research_id,
        ) as reservation:
            try:
                structured, text, tool_calls, usage = await self._invoke(
                    api_key,
                    model,
                    messages,
                    schema,
                    tools,
                    max_output_tokens,
                    account,
                    backend_name,
                )
            except asyncio.CancelledError:
                raise
            except EngineError:
                raise
            except Exception as exc:
                raise _map_error(exc) from exc
            cost = self._cost.settle(reservation, usage)

        self._db.audit(
            "llm",
            "call",
            model,
            {
                "backend": backend_name,
                "model": model,
                "tier": tier,
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cost_usd_micros": cost,
                "research_id": research_id,
            },
        )
        self._cache.put(
            key,
            {
                "structured": structured.model_dump(mode="json") if structured else None,
                "text": text,
                "tool_calls": tool_calls,
            },
            datasets,
        )
        return LlmResult(
            structured, text, tool_calls, usage, cost, False, model, tier, backend_name
        )

    async def _invoke(
        self,
        api_key: str,
        model: str,
        messages: Sequence[Message],
        schema: type[BaseModel] | None,
        tools: Sequence[type[BaseModel]] | None,
        max_output_tokens: int,
        account: str | None = None,
        backend: str = "api_key",
    ) -> tuple[BaseModel | None, str, list[dict[str, Any]], Usage]:
        chat = (
            self._chatgpt_model(api_key, model, account)
            if backend == "chatgpt"
            else self._chat_model(api_key, model, max_output_tokens)
        )
        if schema is not None and backend == "chatgpt":
            # Streaming never fills the SDK's `parsed` field, so ask for a strict JSON schema
            # and validate the text here.
            msg = await chat.bind(response_format=schema).ainvoke(list(messages))
            try:
                value = schema.model_validate_json(_text(msg))
            except ValueError:  # includes pydantic's ValidationError
                raise LlmRefusedSchema() from None
            return value, _text(msg), [], _usage(getattr(msg, "usage_metadata", None))
        if schema is not None:
            runnable = chat.with_structured_output(
                schema, method="json_schema", strict=True, include_raw=True
            )
            out = await runnable.ainvoke(list(messages))
            parsed = out.get("parsed")
            raw = out["raw"]
            if out.get("parsing_error") is not None or not isinstance(parsed, schema):
                raise LlmRefusedSchema()
            return parsed, _text(raw), [], _usage(getattr(raw, "usage_metadata", None))
        if tools:
            msg = await chat.bind_tools(list(tools), strict=True).ainvoke(list(messages))
            calls = [
                {"name": c["name"], "args": c["args"], "id": c.get("id")} for c in msg.tool_calls
            ]
            return None, _text(msg), calls, _usage(getattr(msg, "usage_metadata", None))
        msg = await chat.ainvoke(list(messages))
        return None, _text(msg), [], _usage(getattr(msg, "usage_metadata", None))

    def _chat_model(self, api_key: str, model: str, max_output_tokens: int) -> "ChatOpenAI":
        from langchain_openai import ChatOpenAI  # lazy: ~80 MB, only when AI is used

        return ChatOpenAI(
            model=model,
            api_key=api_key,  # type: ignore[arg-type]
            http_async_client=self._http,
            max_retries=0,
            use_responses_api=True,
            store=False,
            max_tokens=max_output_tokens,  # type: ignore[call-arg]
        )

    def _chatgpt_model(self, token: str, model: str, account: str | None) -> "ChatOpenAI":
        """The Codex endpoint behind ChatGPT sign-in. It only accepts streamed Responses
        requests with `store=false`, takes instructions as a leading `developer` message, and
        refuses output-length limits, so none is sent (the token caps bound use instead)."""
        from langchain_openai import ChatOpenAI  # lazy, as above

        class CodexChat(ChatOpenAI):
            def _get_request_payload(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
                payload: dict[str, Any] = super()._get_request_payload(*args, **kwargs)
                for item in payload.get("input", []):
                    if isinstance(item, dict) and item.get("role") == "system":
                        item["role"] = "developer"
                return payload

        headers = {"originator": "quantora"}
        if account:
            headers["ChatGPT-Account-Id"] = account
        return CodexChat(
            model=model,
            api_key=token,  # type: ignore[arg-type]
            base_url=CHATGPT_BASE_URL,
            default_headers=headers,
            http_async_client=self._http,
            max_retries=0,
            use_responses_api=True,
            store=False,
            streaming=True,
        )


def _text(message: Any) -> str:
    text = getattr(message, "text", "")
    return text if isinstance(text, str) else ""

"""ChatGPT sign-in: OAuth with PKCE, run entirely through the egress gateway.

The flow is the one OpenAI's Codex client uses (the same client id and redirect that
`langchain_openai.chatgpt_oauth` documents). The library's own login helper opens its own
HTTP client, so it is not used: every request here goes through `gateway.request_llm`, which
refuses it outside Hybrid mode and audits it.

Tokens live in the `SecretStore` only. After a sign-in or a refresh they are also sent to the
shell on a private stdout line (`SECRET {json}`) so it can keep them in the Keychain; the
shell passes them back in `init` on the next start. Tokens are never written to disk, logs,
the audit log or error text.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import secrets as pysecrets
import time
import urllib.parse
from collections.abc import Callable
from typing import Any

from quantora_engine.core.errors import EngineError
from quantora_engine.core.secrets import SecretStore
from quantora_engine.net.gateway import EgressGateway

log = logging.getLogger(__name__)

CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
AUTHORIZE_URL = "https://auth.openai.com/oauth/authorize"
TOKEN_URL = "https://auth.openai.com/oauth/token"  # noqa: S105
SCOPE = "openid profile email offline_access"
CLAIMS = "https://api.openai.com/auth"
REDIRECT_PORT = 1455  # the redirect registered for this client: the port cannot change
REDIRECT_PATH = "/auth/callback"
REDIRECT_URI = f"http://localhost:{REDIRECT_PORT}{REDIRECT_PATH}"
LOGIN_TIMEOUT_S = 300.0
REFRESH_SKEW_S = 300
MODELS_URL = "https://chatgpt.com/backend-api/codex/models?client_version=1.0.0"
PROVIDER = "chatgpt"
TOKEN_NAMES = (
    "chatgpt.access_token",
    "chatgpt.refresh_token",
    "chatgpt.account_id",
    "chatgpt.expires_at",
    "chatgpt.email",
    "chatgpt.plan",
)

SecretSink = Callable[[dict[str, Any]], None]


class ChatGptError(EngineError):
    status = 409


def _login_failed(why: str) -> ChatGptError:
    return ChatGptError(
        "llm.chatgpt_login_failed",
        f"ChatGPT sign-in did not finish: {why}",
        "Try Sign in again.",
    )


def signed_out() -> ChatGptError:
    return ChatGptError(
        "llm.chatgpt_signed_out",
        "You are not signed in to ChatGPT, so nothing was sent.",
        "Sign in with ChatGPT in Settings, under AI.",
    )


def _models_failed(status: int | None) -> ChatGptError:
    why = f" (the service answered {status})" if status else ""
    return ChatGptError(
        "llm.chatgpt_models_unavailable",
        f"The list of ChatGPT models could not be fetched{why}.",
        "Type the model id yourself, or pick one from the starter list.",
    )


def parse_model_ids(body: Any) -> list[str]:
    """Model ids from a list reply: `{"models": [...]}`, `{"data": [...]}` or a bare list, each
    item a string or an object with `slug`, `id` or `model`. Hidden entries are skipped."""
    items = body
    if isinstance(body, dict):
        items = body.get("models", body.get("data"))
    if not isinstance(items, list):
        raise ValueError("no model list")
    found: list[str] = []
    for item in items:
        if isinstance(item, str):
            name = item
        elif isinstance(item, dict):
            if item.get("visibility") in {"hide", "hidden", "none"}:
                continue
            name = next(
                (item[k] for k in ("slug", "id", "model") if isinstance(item.get(k), str)), ""
            )
        else:
            continue
        if name and name not in found:
            found.append(name)
    return found


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def pkce_pair() -> tuple[str, str]:
    verifier = _b64(pysecrets.token_bytes(64))
    return verifier, _b64(hashlib.sha256(verifier.encode("ascii")).digest())


def authorize_url(state: str, challenge: str) -> str:
    query = urllib.parse.urlencode(
        {
            "client_id": CLIENT_ID,
            "response_type": "code",
            "redirect_uri": REDIRECT_URI,
            "scope": SCOPE,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
        }
    )
    return f"{AUTHORIZE_URL}?{query}"


def jwt_claims(token: str | None) -> dict[str, Any]:
    """The unverified payload of a JWT. Only used to read the account id, email and plan."""
    try:
        part = (token or "").split(".")[1]
        return dict(json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))))
    except (IndexError, ValueError, TypeError):
        return {}


_PAGE = (
    "<!doctype html><meta charset=utf-8><title>Quantora</title>"
    "<body style='font:16px system-ui;margin:3rem'><p>{}</p></body>"
)


class ChatGptAuth:
    def __init__(
        self,
        gateway: EgressGateway,
        secrets: SecretStore,
        sink: Callable[[], SecretSink | None],
        clock: Callable[[], float] = time.time,
        audit: Callable[[str, bool], None] | None = None,
    ) -> None:
        self._gateway = gateway
        self._secrets = secrets
        self._sink = sink
        self._clock = clock
        self._audit = audit
        self._login: asyncio.Task[None] | None = None
        self._servers: list[asyncio.Server] = []
        self._refresh_lock = asyncio.Lock()
        self.last_error: str | None = None

    # -- state -------------------------------------------------------------

    def signed_in(self) -> bool:
        return bool(self._secrets.get("chatgpt.refresh_token"))

    def status(self) -> dict[str, Any]:
        s = self._secrets.get
        expires = float(s("chatgpt.expires_at") or 0)
        return {
            "signed_in": self.signed_in(),
            "signing_in": self._login is not None and not self._login.done(),
            "email": s("chatgpt.email"),
            "plan": s("chatgpt.plan"),
            "expires_at_ms": int(expires * 1000) if expires else None,
            "error": self.last_error,
        }

    # -- sign in -----------------------------------------------------------

    async def start_login(self) -> str:
        """Open the loopback listener and return the URL to show in the browser."""
        await self._stop_login()
        self.last_error = None
        verifier, challenge = pkce_pair()
        state = _b64(pysecrets.token_bytes(24))
        result: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        used = False

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            nonlocal used
            try:
                head = (await asyncio.wait_for(reader.readline(), 10)).decode("latin-1")
                target = head.split(" ")[1] if head.count(" ") >= 2 else ""
                url = urllib.parse.urlsplit(target)
                q = dict(urllib.parse.parse_qsl(url.query))
                ok = (
                    url.path == REDIRECT_PATH
                    and not used
                    and hmac.compare_digest(q.get("state", ""), state)
                    and bool(q.get("code"))
                )
                if url.path != REDIRECT_PATH:
                    status, body = "404 Not Found", _PAGE.format("Not found.")
                elif ok:
                    used = True  # one use only
                    status, body = "200 OK", _PAGE.format("Signed in. You can close this tab.")
                    if not result.done():
                        result.set_result(q["code"])
                else:
                    status, body = (
                        "400 Bad Request",
                        _PAGE.format("This sign-in link is not valid."),
                    )
                data = body.encode()
                writer.write(
                    f"HTTP/1.1 {status}\r\nContent-Type: text/html; charset=utf-8\r\n"
                    f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n".encode()
                    + data
                )
                await writer.drain()
            except (TimeoutError, OSError, IndexError):
                pass
            finally:
                writer.close()

        for host in ("127.0.0.1", "::1"):
            try:
                self._servers.append(await asyncio.start_server(handle, host, REDIRECT_PORT))
            except OSError:
                if host == "127.0.0.1":
                    await self._stop_login()
                    raise ChatGptError(
                        "llm.chatgpt_port_busy",
                        f"Port {REDIRECT_PORT} is in use, so ChatGPT sign-in cannot start.",
                        "Close the program using it (often the Codex CLI) and try again.",
                    ) from None
        self._login = asyncio.ensure_future(self._finish(result, verifier))
        return authorize_url(state, challenge)

    async def _finish(self, result: "asyncio.Future[str]", verifier: str) -> None:
        try:
            code = await asyncio.wait_for(result, LOGIN_TIMEOUT_S)
            payload = await self._form(
                {
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": REDIRECT_URI,
                    "client_id": CLIENT_ID,
                    "code_verifier": verifier,
                }
            )
            self._store(payload, previous_refresh=None)
        except TimeoutError:
            self.last_error = "No sign-in arrived within 5 minutes."
        except EngineError as exc:
            self.last_error = exc.message
        except Exception:
            log.exception("ChatGPT sign-in failed.")
            self.last_error = "The sign-in could not be completed."
        finally:
            await self._close_servers()

    async def _stop_login(self) -> None:
        task, self._login = self._login, None
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._close_servers()

    async def _close_servers(self) -> None:
        servers, self._servers = self._servers, []
        for s in servers:
            s.close()
        for s in servers:
            await s.wait_closed()

    async def aclose(self) -> None:
        await self._stop_login()

    # -- tokens ------------------------------------------------------------

    async def _form(self, data: dict[str, str]) -> dict[str, Any]:
        got = await self._gateway.request_llm(
            "POST",
            TOKEN_URL,
            provider=PROVIDER,
            content=urllib.parse.urlencode(data).encode(),
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
            timeout=30.0,
        )
        if got.status_code >= 400:
            # The body can name the problem but never carries our secrets; keep it out of the text.
            raise _login_failed(f"OpenAI answered {got.status_code}.")
        try:
            body = got.json()
        except ValueError:
            raise _login_failed("the answer was not understood.") from None
        if not isinstance(body, dict) or not body.get("access_token"):
            raise _login_failed("the answer had no access token.")
        return body

    def _store(self, payload: dict[str, Any], *, previous_refresh: str | None) -> None:
        refresh = payload.get("refresh_token") or previous_refresh
        if not refresh:
            raise _login_failed("the answer had no refresh token.")
        try:
            expires_in = int(payload.get("expires_in") or 0)
        except (TypeError, ValueError):
            expires_in = 0
        if expires_in <= 0:
            raise _login_failed("the answer had no usable expiry.")
        id_claims = jwt_claims(payload.get("id_token"))
        auth = id_claims.get(CLAIMS)
        auth = auth if isinstance(auth, dict) else {}
        values = {
            "chatgpt.access_token": str(payload["access_token"]),
            "chatgpt.refresh_token": str(refresh),
            "chatgpt.expires_at": str(self._clock() + expires_in),
        }
        account = auth.get("chatgpt_account_id") or self._secrets.get("chatgpt.account_id")
        email = id_claims.get("email") or self._secrets.get("chatgpt.email")
        plan = auth.get("chatgpt_plan_type") or self._secrets.get("chatgpt.plan")
        for name, value in (
            ("chatgpt.account_id", account),
            ("chatgpt.email", email),
            ("chatgpt.plan", plan),
        ):
            if isinstance(value, str) and value:
                values[name] = value
        for name, value in values.items():
            self._secrets.set(name, value)
            if self._audit is not None and name == "chatgpt.refresh_token":
                self._audit(name, False)  # the name only
        sink = self._sink()
        if sink is not None:
            sink({"set": values})

    async def access(self) -> tuple[str, str | None]:
        """A fresh access token and the account id. Refreshes through the gateway when due."""
        refresh = self._secrets.get("chatgpt.refresh_token")
        if not refresh:
            raise signed_out()
        async with self._refresh_lock:
            expires = float(self._secrets.get("chatgpt.expires_at") or 0)
            token = self._secrets.get("chatgpt.access_token")
            if not token or self._clock() >= expires - REFRESH_SKEW_S:
                refresh = self._secrets.get("chatgpt.refresh_token") or refresh
                try:
                    payload = await self._form(
                        {
                            "grant_type": "refresh_token",
                            "refresh_token": refresh,
                            "client_id": CLIENT_ID,
                        }
                    )
                    self._store(payload, previous_refresh=refresh)
                except ChatGptError as exc:
                    raise ChatGptError(
                        "llm.chatgpt_refresh_failed",
                        "The ChatGPT session could not be renewed, so nothing was sent.",
                        "Sign in with ChatGPT again in Settings, under AI.",
                    ) from exc
            token = self._secrets.get("chatgpt.access_token")
        if not token:
            raise signed_out()
        return token, self._secrets.get("chatgpt.account_id")

    async def list_models(self) -> list[str]:
        """The model ids this ChatGPT session offers, from the Codex backend's model list.

        That endpoint is not a documented API, so the reply is read leniently and any problem
        is a plain refusal: the caller keeps its typed ids and starter list.
        """
        token, account = await self.access()
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "originator": "quantora",
        }
        if account:
            headers["ChatGPT-Account-Id"] = account
        got = await self._gateway.request_llm(
            "GET",
            MODELS_URL,
            provider=PROVIDER,
            headers=headers,
            timeout=30.0,
        )
        if got.status_code >= 400:
            raise _models_failed(got.status_code)
        try:
            ids = parse_model_ids(got.json())
        except ValueError:
            ids = []
        if not ids:
            raise _models_failed(None)
        return ids

    def sign_out(self) -> None:
        for name in TOKEN_NAMES:
            self._secrets.remove(name)
        if self._audit is not None:
            self._audit("chatgpt.refresh_token", True)
        sink = self._sink()
        if sink is not None:
            sink({"remove": list(TOKEN_NAMES)})
        self.last_error = None

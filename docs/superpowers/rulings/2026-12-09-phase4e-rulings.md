# Phase 4E rulings: ChatGPT sign-in

**Outcome: built.** The owner decided on 2026-12-10 that ChatGPT sign-in from Quantora is allowed (spike S2 item e). The backend is opt-in; the API key stays the default.

## Spike S2 findings (from the installed `langchain-openai` 1.8.8 source)

- **(a) Implementation.** `langchain_openai.chatgpt_oauth` implements the PKCE flow and `chat_models/codex.py` the Codex chat model. Both open their own HTTP client and write tokens to `~/.langchain/chatgpt-auth.json`, so neither is used. Quantora writes the flow itself with the same constants, through the gateway, and keeps tokens in the Keychain.
- **(b) Hosts.** Authorize and token: `auth.openai.com` (`/oauth/authorize`, `/oauth/token`). Inference: `https://chatgpt.com/backend-api/codex`. Client id `app_EMoamEEZ73f0CkXaXp7hrann` is OpenAI's Codex client. Its registered redirect is `http://localhost:1455/auth/callback`; the port cannot change.
- **(c) Wire constraints.** Responses API only; `store` must be false; streaming is required; the system prompt goes in as a leading `developer` input message; headers `Authorization: Bearer`, `ChatGPT-Account-Id`, `originator`. Output-length limits are not sent.
- **(d) Tokens.** The token response carries `expires_in`; the refresh token rotates and is kept when a refresh omits it. Account id, email and plan come from the id token's claims. Refresh happens 5 minutes before expiry.
- **(e) Terms.** Decided by the owner: allowed.

## Rulings

- **R14.** `LLM_HOSTS` now holds `api.openai.com`, `auth.openai.com` and `chatgpt.com`. The gateway cannot tell which backend asked, so all three are Hybrid-only together; the LLM client only sends to the ChatGPT hosts when `llm_backend == "chatgpt"`.
- **R15 (stdout amendment).** After `READY`, the engine may write `SECRET {json}` lines on stdout: `{"set": {name: value}}` or `{"remove": [name]}`, only for the `chatgpt.*` names. The shell stores them in the Keychain and ignores any other name. stdout is a private pipe to the shell (see SECURITY.md). Tokens are also in the engine's log redaction list, and the audit log records the name only.
- **R16.** The loopback listener is in the engine, not the shell, on `127.0.0.1` and `::1` port 1455, single use, `state` checked with a constant-time compare, closed after the first valid callback or after 5 minutes. A busy port gives `llm.chatgpt_port_busy` (the Codex CLI uses the same port).
- **R17.** The webview opens the sign-in page only through the `open_sign_in` command, which accepts only `https://auth.openai.com/` addresses.
- **R18.** Structured output on this backend: streaming never fills the SDK's `parsed` field, so the client asks for a strict JSON schema with `bind(response_format=schema)` and validates the text itself.
- **R19.** Cost is 0 dollars. Caps are the daily request and token caps from 4A. A tier needs a model id but no price.
- **R21 (auto mode).** `llm_backend = "auto"`: each call tries the ChatGPT sign-in first and uses the API key when ChatGPT cannot serve it: signed out, session expired or refresh failed, a plan limit (HTTP 429 after the gateway's retries), the daily request or token caps, an unknown model, or an unclassified failure. The result and the report say why (`fell_back_from`). The API key's dollar caps still apply to the fallback. Offline, Sync, a refused payload or an unset API key do not fall back; with no API key set, the ChatGPT reason is the one shown. Cost estimates in `auto` use the API key's prices (the worst case) when its models are set.
- **R20.** Not verified live: which model ids the subscription accepts, whether the backend accepts every strict schema Quantora sends, and the real error body on a plan limit (it maps to `llm.call_failed` for now). The owner checks these in `docs/VERIFICATION.md`.
- **R22 (model list).** "Fetch models from ChatGPT" calls `GET chatgpt.com/backend-api/codex/models?client_version=1.0.0` through the gateway with the session. The endpoint is undocumented (recalled from OpenAI's Codex CLI, not confirmed), so the reply is read leniently and a failure is a plain message; typed ids and the starter list always work. Not verified against the live service.

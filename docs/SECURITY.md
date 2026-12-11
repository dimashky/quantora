# Security and process lifecycle

Source: design §2.

## Process
- **Single instance** via `tauri-plugin-single-instance`, so only one engine holds the DuckDB file lock.
- **Start.** Rust starts `engine/.venv/bin/python -m quantora_engine` directly, in a new process group. uv is never run at runtime, so launching cannot resolve or download anything.
- **Handshake.** The first stdin line is `{"type":"init","token":<256-bit>,"secrets":{...}}`. The engine binds `127.0.0.1:0` and prints `READY port=N`. Rust waits up to 20 s, then hands `{port, token}` to the UI. Logs go to files, never stdout. After `READY`, stdout is a private pipe to the shell that carries only `SECRET {json}` lines (a ChatGPT token to keep in the Keychain; the shell accepts `chatgpt.*` names only and drops anything else).
- **Shutdown.** Rust sends `shutdown` over stdin. The engine cancels tasks, runs a DuckDB `CHECKPOINT`, closes SQLite and exits. After 5 s Rust sends SIGTERM to the group, and after 2 s more SIGKILL. The engine also exits on stdin EOF.
- **Crash.** Restart with backoff (1, 2, 4, 8 s; at most 5 tries). Running tasks become `interrupted`.
- **Migrations.** Both databases have `schema_version` and ordered migrations. The file is copied to `*.pre-vN.bak` first, and the engine refuses to start if a migration fails.

## Auth and hardening
- HTTP uses `Authorization: Bearer`. The WebSocket token goes in `Sec-WebSocket-Protocol`, never in a URL.
- Requests whose `Host` is not `127.0.0.1:N` are rejected (blocks DNS rebinding).
- CORS allows only `tauri://localhost` and the Vite dev origin. Access logs are off.
- CSP: `default-src 'self'; connect-src 'self' ipc: http://ipc.localhost http://127.0.0.1:* ws://127.0.0.1:*; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'`. Inline styles are needed for Radix's scroll lock. Fonts are bundled, with no CDN.

## Secrets
- Held only in the macOS Keychain through the `keyring` crate with the `apple-native` feature. Without it, keyring v3 silently falls back to an in-memory mock.
- Alpaca credentials are a key ID plus a secret key, and a key type (paper or live) that picks the trading-API host.
- On save, Rust writes the Keychain, then sends `secret.update` over stdin. The engine keeps the value in memory only.
- Logs redact known key patterns, and a test checks it. The audit log records that a key was added or removed, never its value.

## Network
- Modes: `offline` (default; the gateway refuses everything), `sync` (provider hosts only) and `hybrid` (same as `sync` in Phase 1). Switching to offline cancels in-flight requests.
- Egress allowlist: `data.alpaca.markets`, `paper-api.alpaca.markets`, `api.alpaca.markets`, `data-api.binance.vision`, `api.binance.com`.
- No telemetry and no update checks. See [ADR 005](adr/005-network-modes-and-egress.md).

## Model workers

Downloads go only to `huggingface.co` and `us.aws.cdn.hf.co`, with no Authorization header. A worker is spawned with an allowlist environment (`HF_HUB_OFFLINE=1`, no proxy variables, no secrets) and a socket guard that refuses anything but loopback and Unix sockets.

## AI requests (Phase 4)

- Language-model calls leave only through `EgressGateway.request_llm`, to `api.openai.com`, in Hybrid mode. Offline sends nothing; Sync refuses with `network.llm_needs_hybrid`. The plain `request` path refuses LLM hosts in every mode.
- The SDK is given an httpx client whose transport is the gateway, with no redirects, no proxy variables and no SDK-side retries. LangSmith tracing is forced off in `quantora_engine/llm/__init__.py`. Only that package may import `langchain` or `openai`.
- The OpenAI key (`openai.api_key`) lives in the Keychain and reaches the engine over stdin like the Alpaca key. The SDK never reads `OPENAI_API_KEY` from the environment. Audit rows name the secret, never its value.
- Prompts and responses are not stored in the audit log or the ledger (`llm_calls`). A request is sent with `store: false` and is refused, never trimmed, above `llm_max_input_chars`.
- Every call needs a Cost Manager reservation. Caps are hard: per call, per run, per day and per month.
- ChatGPT sign-in (opt-in backend) talks to `auth.openai.com` and `chatgpt.com` only through the same gateway, in Hybrid mode. Its OAuth redirect is a single-use, `state`-checked listener on `127.0.0.1`/`::1` port 1455, open for at most 5 minutes. Tokens live in memory and the Keychain, never on disk, in logs, in the audit log or in the webview; the webview can only open `https://auth.openai.com/` pages, through one command. Sign out removes them from both.

## Chart assistant (Phase 4G)

- The assistant (Asset view, Assistant tab) uses the same gateway path, Hybrid-only, caps and ledger as Research. Each turn sends your question, the open chart's state (instrument, timeframe, switched-on indicators and layers, drawing labels, the visible time range, a pinned point if any) and compact summaries of stored data. It never sends bars or files.
- With "confirm each run" on, the first send of a chat session shows exactly what will be sent and waits for your click. The same session is then not asked again.
- The model only proposes actions from a fixed list. The engine and the app both validate them; a forecast is never started without your click. Every applied action is listed with Undo. Drawings are stored on your machine in the engine database and labelled "AI-drawn".

### MCP chart research

Remote chart research is disabled until a source is enabled in AI Settings. Quantora checks approval for the exact HTTPS endpoint, tool schema and market fields before calling a tool. The engine gateway refuses redirects and non-public destinations and pins the checked address for the connection. Optional bearer tokens use the macOS Keychain. Responses are treated as external evidence, and chart coordinates come from local data.

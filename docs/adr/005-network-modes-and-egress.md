# ADR 005: Network modes and the egress gateway

Status: accepted

## Context
Quantora is local-first and private. The user must be able to trust that nothing leaves the machine unless they allow it.

## Decision
- All outbound traffic goes through one `EgressGateway`.
- Modes: `offline` (default on first launch; refuses everything), `sync` (provider hosts only), `hybrid` (the same as `sync` in Phase 1).
- The allowlist is `data.alpaca.markets`, `paper-api.alpaca.markets`, `api.alpaca.markets`, `data-api.binance.vision` and `api.binance.com`.
- Every egress request is audit-logged. There is no telemetry and no update check.

## Consequences
- Switching to offline cancels in-flight requests.
- Offline mode covers the app's own traffic only. It is not an OS firewall (see KNOWN_LIMITATIONS). The release check uses `nettop` and `lsof` to catch bypasses.
- Adding a provider means adding its host to the allowlist.

## Alternatives
- **Online by default:** less private, and it surprises users.
- **An OS-level firewall:** needs elevated privileges and is out of scope for Phase 1.

- Model weights use `download()` and `MODEL_HOSTS` (`huggingface.co`, `us.aws.cdn.hf.co`). `request()` is unchanged and does not follow redirects. See [ADR 008](008-model-platform.md).

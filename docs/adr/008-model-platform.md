# ADR 008: Model worker protocol, residency lease, and download path

Status: accepted

## Context
Phase 3 runs a forecasting model on a 16 GB Mac without putting torch in the engine process, and without letting a download leave the allowlist.

## Decision
- The engine speaks JSON lines on stdio. Arrays are temporary Arrow IPC files. The message set is version 1.
- Each resident model holds one lease on a separate model memory pool for as long as its process is alive. A forecast does not take a second model lease.
- Weight downloads use `EgressGateway.download`. `request()` does not follow redirects and does not accept model hosts. Redirects are checked one hop at a time and only `huggingface.co` and `us.aws.cdn.hf.co` are allowed.

## Consequences
- Unload is process exit, so the operating system reclaims the memory.
- A hash mismatch deletes the file and does not mark the model installed.
- An unknown CDN host fails closed until a reviewed change adds it.

## Alternatives
- `.npy` files were the design default. The approved lock is Arrow IPC, and pyarrow is already an engine dependency.
- Following redirects inside `request()` would change every provider call.

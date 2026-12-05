# ADR 004: Python 3.12 engine and model-worker isolation

Status: accepted

## Context
Kronos pins `pandas==2.2.2`, which has no cp313 wheels, and accepts at most 512 bars of context. This Mac has Python 3.13 installed. Models must give memory back to the OS when unloaded.

## Decision
- The engine runs on **Python 3.12** (`>=3.12,<3.13`), managed with uv.
- In Phase 3, each model runs in its **own worker process** with its own environment. Kronos is vendored at a pinned commit.

## Consequences
- Unloading a model means its process exits, so all memory returns to the OS.
- Kronos's pins cannot conflict with the engine's dependencies, including `exchange_calendars`' pandas.
- Inter-process communication and per-model environments add some complexity.

## Alternatives
- **Python 3.13 engine:** blocked by the pandas pin.
- **In-process models:** memory is not reliably returned, and dependencies would collide.

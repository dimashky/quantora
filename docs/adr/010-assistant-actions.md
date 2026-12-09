# ADR 010: The chart assistant proposes actions; the engine and the app decide

**Status:** accepted (Phase 4G). **Amends:** ADR 009, which said the model never chooses tools.

## Context

The owner wants an assistant inside the Asset view that can chat, switch indicators, forecasts and panels on and off, and draw on the chart. Research (ADR 009) is a fixed pipeline and the model only writes the report.

## Decision

- **One strict schema per call.** The model answers with `AssistantTurn {reply, evidence_ids, actions[], fetch[]}`. There is no tool-calling loop, so it works the same on the API key and ChatGPT backends and reuses the structured-output path.
- **Proposals, not powers.** `actions` are proposals from a fixed list. The engine checks each against the indicator registry, the stored bars (times snap to bars, prices must be near the chart's range), the stored timeframes and the wording filter. The app checks again through `layout.ts sanitize`. The model cannot run code, SQL or read files.
- **Read-only data on request.** `fetch[]` names tools from the research registry, bound to the open asset. One extra round at most (two calls per turn).
- **Reversible and visible.** Actions apply at once; the chat lists each with Undo. Drawings are saved in the engine DB, labelled AI-drawn, and can be deleted or restored.
- **Forecasts need the owner.** `request_forecast` only produces a confirmation card; the app starts the task after a click.
- **Confirmation once per chat session** when `llm_confirm_each_run` is on.
- **Cost.** Light tier, 700 output tokens, a per-session spend key (`assistant:<id>`), and the schema's size counts in the estimate.

## Consequences

- Replies are not streamed (the gateway buffers); a "working" state shows meanwhile.
- A model can propose a wrong but valid-looking level; it is labelled, cited when it has evidence, and undoable.
- ChatGPT acceptance of the strict schema is verified only with scripted replies.

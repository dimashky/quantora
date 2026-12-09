# ADR 009: LangChain for model calls, Quantora's own pipeline for orchestration

**Status:** accepted (owner decision L1, 2026-12-09).

**Context.** Phase 4 adds an OpenAI reasoning layer. It must stay inside the egress gateway, the cost caps and the 16 GB budget.

**Decision.** Calls use `langchain-openai` `ChatOpenAI` (Responses API, `store=False`, `max_retries=0`, a gateway-backed httpx client, explicit API key). LangChain is imported only in `quantora_engine/llm/`, lazily (about 82 to 86 MB footprint, spike 1). Orchestration is a fixed state machine in `research/task.py`: plan, resource plan, tools, forecasts, analysts, validator, report, store. LangGraph and agent SDKs are not used.

**Consequences.** The model never chooses tools or runs code. At most 6 calls per run. Every claim cites stored evidence. A deterministic local report is the fallback for every model failure. The cost of a LangChain upgrade is re-running spike 1.

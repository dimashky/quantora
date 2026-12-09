# Phase 4E rulings: ChatGPT sign-in (spike S2)

**Outcome: the gate is closed. 4E stops after the spike, and the API-key backend is the only one shipped.**

## Findings (collected 2026-12-09, from public docs; verify before relying on them)

- **(a) Implementation.** LangChain documents an `openai_codex` provider in Deep Agents Code
  (docs.langchain.com/oss/deepagents/code/providers), and `langchain-openai` 1.3.1 or later ships
  OAuth helpers in `langchain_openai.chatgpt_oauth` (PKCE authorization-code flow). A separate
  `ChatOpenAICodex` class was proposed in langchain-ai/langchain PR 37569; its release status was not
  confirmed. Several unofficial wrappers exist (`langchain-codex-oauth`, `langchain-codex-plus`); they are not
  considered.
- **(b) Hosts.** Not recorded. They must be read from the helper's source and checked against OpenAI's
  documentation before any host joins `LLM_HOSTS`. The subscription endpoint is a different protocol from
  `api.openai.com`, so the exact inference base URL is needed.
- **(c) Models and features.** Not verified (structured output and tool calls on subscription models).
- **(d) Token lifetime and refresh.** Not verified.
- **(e) Terms.** Not decided. Pydantic's docs note that Codex backend use is governed by the user's agreement with
  OpenAI. The sign-in client is OpenAI's own first-party Codex client; reusing it from a third-party desktop app
  may not be permitted.

## Ruling

R14. 4E-T1 to T5 are **not built**. Reasons: (e) is the owner's decision and is unresolved; the flow would reuse a
first-party OAuth client identity, which is not ours to assume; and (b) to (d) are unverified. Nothing in the
engine or UI offers ChatGPT sign-in. The `chatgpt` backend value, token and request caps, and `chatgpt.*`
secret names from 4A stay, unused.

## What the owner needs to do to reopen it

1. Read OpenAI's current terms for ChatGPT sign-in from third-party apps and decide.
2. If allowed, reopen 4E from T1, after recording (b) to (d) from the installed `langchain-openai` source.

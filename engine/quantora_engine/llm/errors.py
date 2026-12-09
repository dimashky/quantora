"""Plain-language errors for language-model calls."""

from quantora_engine.core.errors import EngineError


class LlmError(EngineError):
    status = 409


class LlmOffline(LlmError):
    def __init__(self) -> None:
        super().__init__(
            "llm.offline",
            "Quantora is offline, so no AI request was sent.",
            "Switch the network mode to Hybrid in Settings to use AI.",
        )


class LlmNeedsHybrid(LlmError):
    def __init__(self) -> None:
        super().__init__(
            "llm.needs_hybrid",
            "AI requests are only sent in Hybrid mode, so nothing was sent.",
            "Switch to Hybrid in Settings.",
        )


class LlmNoCredentials(LlmError):
    def __init__(self) -> None:
        super().__init__(
            "llm.no_credentials",
            "No OpenAI API key is stored, so nothing was sent.",
            "Add your key in Settings, under AI.",
        )


class LlmModelUnknown(LlmError):
    def __init__(self, tier: str) -> None:
        super().__init__(
            "llm.model_unknown",
            f"No model is chosen for the {tier} tier, so nothing was sent.",
            "Choose a model in Settings, under AI.",
        )


class LlmAuthFailed(LlmError):
    def __init__(self) -> None:
        super().__init__(
            "llm.auth_failed",
            "OpenAI did not accept the credentials.",
            "Check the key, or sign in again, in Settings, under AI.",
        )


class LlmRateLimited(LlmError):
    def __init__(self) -> None:
        super().__init__(
            "llm.rate_limited",
            "OpenAI is asking Quantora to slow down.",
            "Try again in a minute.",
        )


class LlmRefusedSchema(LlmError):
    def __init__(self) -> None:
        super().__init__(
            "llm.refused_schema",
            "The AI answered in a shape Quantora could not use.",
            "Nothing was acted on. Try again.",
        )


class LlmPayloadTooLarge(LlmError):
    status = 422

    def __init__(self, chars: int, cap: int) -> None:
        super().__init__(
            "llm.payload_too_large",
            f"This request is {chars:,} characters, above the {cap:,} limit, so nothing was sent.",
            "Quantora never trims what it sends. Ask about less, or raise the limit in Settings.",
        )


class LlmCallFailed(LlmError):
    status = 502

    def __init__(self, status: int | None = None) -> None:
        super().__init__(
            "llm.failed",
            "The AI request failed" + (f" (the service answered {status})." if status else "."),
            "Nothing was acted on. Try again later.",
        )

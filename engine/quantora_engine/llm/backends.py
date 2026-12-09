"""How a call authenticates. The API-key backend is the default; ChatGPT sign-in is Phase 4E."""

from typing import Protocol

from quantora_engine.core.secrets import SecretStore
from quantora_engine.llm.errors import LlmNoCredentials


class LlmBackend(Protocol):
    name: str

    def api_key(self, secrets: SecretStore) -> str:
        """The bearer value, or `LlmNoCredentials`. Never logged or audited."""
        ...


class ApiKeyBackend:
    name = "api_key"

    def api_key(self, secrets: SecretStore) -> str:
        key = secrets.get("openai.api_key")
        if not key:
            raise LlmNoCredentials()
        return key


def backend_for(name: str) -> LlmBackend:
    if name == "api_key":
        return ApiKeyBackend()
    raise LlmNoCredentials()  # ChatGPT sign-in is not available yet

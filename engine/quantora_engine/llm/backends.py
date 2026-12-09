"""How a call authenticates: an API key (the default), or an opt-in ChatGPT sign-in."""

from typing import Protocol

from quantora_engine.core.secrets import SecretStore
from quantora_engine.llm.chatgpt_auth import signed_out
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


class ChatGptBackend:
    """Signed in with ChatGPT. The token is fetched (and renewed) by `ChatGptAuth.access`;
    this only says whether a session exists."""

    name = "chatgpt"

    def api_key(self, secrets: SecretStore) -> str:
        if not secrets.get("chatgpt.refresh_token"):
            raise signed_out()
        return ""


def backend_for(name: str) -> LlmBackend:
    if name == "api_key":
        return ApiKeyBackend()
    if name == "chatgpt":
        return ChatGptBackend()
    raise LlmNoCredentials()

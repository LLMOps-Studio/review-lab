"""Chat clients of the gateway models."""

from langchain_ollama import ChatOllama
from llmops_common.client.auth import GatewayAuth
from llmops_common.config.settings import settings

from .models import ReviewDraft


class ChatModels:
    """One ChatOllama client for each model name, made on first use.

    The client asks for JSON in the ReviewDraft shape. Each call stops after
    OLLAMA_TIMEOUT_SECONDS, so a slow model gives an error and does not block
    the request.
    """

    def __init__(self) -> None:
        self._clients: dict[str, ChatOllama] = {}

    def get(self, name: str | None) -> ChatOllama:
        name = name or settings.OLLAMA_DEFAULT_MODEL
        if name not in self._clients:
            self._clients[name] = ChatOllama(
                base_url=settings.OLLAMA_HOST,
                model=name,
                temperature=0.1,
                format=ReviewDraft.model_json_schema(),
                client_kwargs=self.client_kwargs(),
            )
        return self._clients[name]

    @staticmethod
    def client_kwargs() -> dict:
        """httpx options: the call timeout and, behind llmops-gateway, the API key."""
        options = dict(GatewayAuth.langchain_ollama_kwargs().get("client_kwargs", {}))
        options["timeout"] = settings.OLLAMA_TIMEOUT_SECONDS
        return options

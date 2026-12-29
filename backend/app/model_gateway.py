"""The single route to any language model. Only the mock provider exists until P3."""

import hashlib
from typing import Protocol

from pydantic import BaseModel, Field

from app.config import Settings


class ModelRequest(BaseModel):
    client_id: str
    purpose: str
    prompt: str = Field(min_length=1, max_length=50_000)


class ModelResponse(BaseModel):
    provider: str
    text: str
    mocked: bool


class ModelProvider(Protocol):
    async def complete(self, request: ModelRequest) -> ModelResponse: ...


class MockProvider:
    """Deterministic and offline: the same request always gives the same text."""

    async def complete(self, request: ModelRequest) -> ModelResponse:
        digest = hashlib.sha256(request.model_dump_json().encode()).hexdigest()[:12]
        return ModelResponse(
            provider="mock", text=f"[mock:{request.purpose}:{digest}]", mocked=True
        )


def build_model_provider(settings: Settings) -> ModelProvider:
    if settings.model_provider == "mock":
        return MockProvider()
    raise RuntimeError("The Claude provider arrives in P3. Set ERP_MODEL_PROVIDER=mock.")

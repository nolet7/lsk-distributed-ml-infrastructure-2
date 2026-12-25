"""OpenAI-compatible request and response schemas."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    name: str | None = None
    tool_call_id: str | None = None
    tool_calls: list[dict[str, Any]] | None = None


class ChatCompletionRequest(BaseModel):
    model: str = "local-cpu-llama"
    messages: list[ChatMessage]
    temperature: float = 0.0
    max_tokens: int = 256
    stream: bool = False
    tools: list[dict[str, Any]] | None = None
    user: str | None = None


class Usage(BaseModel):
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class ChatCompletionResponse(BaseModel):
    id: str
    object: str = "chat.completion"
    created: int
    model: str
    choices: list[dict[str, Any]]
    usage: Usage
    provider: str = "ai-infra-plane"
    replica_id: str
    degraded: bool = False
    engine: str


class ModelCard(BaseModel):
    id: str
    object: str = "model"
    created: int = 0
    owned_by: str
    permission: list[dict[str, Any]] = Field(default_factory=list)

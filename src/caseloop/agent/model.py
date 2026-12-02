"""The model interface. FakeModel (agent/fake.py) and GeminiModel (agent/gemini.py) implement it.

A model is driven turn by turn: the loop sends the results of the previous
turn's tool calls, and the model answers with more tool calls or with a final
text (no tool calls = done). This matches how Gemini function calling works.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class ModelError(RuntimeError):
    """The model failed in a way the loop cannot recover from (the attempt fails and is retried)."""


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    name: str
    ok: bool
    content: Any  # parsed JSON on success, an error message for the model on failure


@dataclass(frozen=True)
class ModelTurn:
    tool_calls: list[ToolCall] = field(default_factory=list)
    text: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0


class ModelSession(Protocol):
    async def send(self, results: list[ToolResult]) -> ModelTurn:
        """First call with []; afterwards with the results of the previous turn's calls."""
        ...


class ModelClient(Protocol):
    model_id: str

    def start(self, system: str, task: str, tools: list[ToolSpec]) -> ModelSession: ...


def build_model(backend: str) -> ModelClient:
    """The ModelClient for MODEL_BACKEND (fake | gemini), configured from core.config."""
    from caseloop.core import config

    if backend == "fake":
        from caseloop.agent.fake import FakeModel

        return FakeModel(latency_s=config.FAKE_LATENCY_S)
    if backend == "gemini":
        from caseloop.agent.gemini import GeminiModel, SpendBudget

        return GeminiModel(
            config.GEMINI_MODEL or "", api_key=config.GEMINI_API_KEY,
            temperature=config.GEMINI_TEMPERATURE, base_url=config.GEMINI_BASE_URL,
            budget=SpendBudget(max_calls=config.MAX_MODEL_CALLS_PER_RUN,
                               max_tokens=config.MAX_MODEL_TOKENS_PER_RUN))
    raise ValueError(f"Unknown MODEL_BACKEND {backend!r} (expected fake or gemini)")

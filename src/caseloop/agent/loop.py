"""The bounded tool-calling loop.

Limits:
- at most max_tool_calls tool calls (default 12) and max_turns model turns;
- every model turn and every tool call has its own timeout.

Running out of budget is NOT an error: the loop stops and the review is
published with whatever was staged. Items the agent did not decide count as
not_checked, so earlier issues stay open and the case goes to a human.

A model error or model timeout IS an error: it propagates as ModelError, and
review_job fails the attempt so it can be retried.

Tool errors (wrong arguments, a quote that is not on the page, a timeout) are
given back to the model as the tool's result, so it can correct itself.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from caseloop.agent.model import ModelClient, ModelError, ToolResult, ToolSpec
from caseloop.core.log import get_logger

log = get_logger(__name__)

DEFAULT_MAX_TOOL_CALLS = 12
MODEL_TIMEOUT_S = 180.0  # one turn, including the model's own retries (429 waits up to 60 s)
TOOL_TIMEOUT_S = 20.0


class ToolCaller(Protocol):
    async def list_tools(self) -> list[ToolSpec]: ...

    async def call(self, name: str, args: dict[str, Any]) -> tuple[bool, Any]:
        """(ok, content): content is parsed JSON, or an error message when not ok."""
        ...


class RunStatus(StrEnum):
    COMPLETED = "completed"
    BUDGET_EXCEEDED = "budget_exceeded"


@dataclass
class AgentRun:
    status: RunStatus = RunStatus.COMPLETED
    model_calls: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    final_text: str | None = None
    transcript: list[dict] = field(default_factory=list)  # written by agent/replay.py


def _short(content: Any, limit: int = 2000) -> Any:
    text = content if isinstance(content, str) else json.dumps(content, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


async def run_agent(
    model: ModelClient,
    tools: ToolCaller,
    *,
    system: str,
    task: str,
    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS,
    max_turns: int | None = None,
    model_timeout_s: float = MODEL_TIMEOUT_S,
    tool_timeout_s: float = TOOL_TIMEOUT_S,
    run: AgentRun | None = None,
) -> AgentRun:
    """Pass `run` to keep the counters and transcript even if a model error escapes."""
    specs = await tools.list_tools()
    known = {s.name for s in specs}
    max_turns = max_turns if max_turns is not None else max_tool_calls + 3
    session = model.start(system, task, specs)
    run = run if run is not None else AgentRun()
    results: list[ToolResult] = []

    while True:
        if run.model_calls >= max_turns:
            run.status = RunStatus.BUDGET_EXCEEDED
            return run
        try:
            turn = await asyncio.wait_for(session.send(results), model_timeout_s)
        except TimeoutError:
            raise ModelError(f"model turn timed out after {model_timeout_s:g}s") from None
        run.model_calls += 1
        run.input_tokens += turn.input_tokens
        run.output_tokens += turn.output_tokens
        if turn.text:
            run.transcript.append({"turn": run.model_calls, "text": _short(turn.text)})
        if not turn.tool_calls:
            run.final_text = turn.text
            return run

        results = []
        for call in turn.tool_calls:
            if run.tool_calls >= max_tool_calls:
                run.status = RunStatus.BUDGET_EXCEEDED
                return run
            run.tool_calls += 1
            t0 = time.perf_counter()
            if call.name not in known:
                ok, content = False, f"Unknown tool {call.name!r}. Available: {sorted(known)}"
            elif not isinstance(call.args, dict):
                ok, content = False, "Tool arguments must be a JSON object."
            else:
                try:
                    ok, content = await asyncio.wait_for(tools.call(call.name, call.args),
                                                         tool_timeout_s)
                except TimeoutError:
                    ok, content = False, f"{call.name} timed out after {tool_timeout_s:g}s."
            log.info("tool_call", tool=call.name, ok=ok,
                     duration_ms=round((time.perf_counter() - t0) * 1000, 1),
                     error=None if ok else _short(content, 300))
            results.append(ToolResult(call.id, call.name, ok, content))
            run.transcript.append({"turn": run.model_calls, "tool": call.name, "args": call.args,
                                   "ok": ok, "result": _short(content)})

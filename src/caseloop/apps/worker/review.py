"""One review, end to end: start an attempt, run the agent, publish (DESIGN.md C + D).

The RabbitMQ consumer (Phase 3) and the dev-only review-now endpoint both call
review_job(). Retries, the dead-letter queue and the attempt failure path are
added with the consumer in Phase 3; for now an exception simply propagates.

Two ways for the agent to reach the tools:
- MCPToolCaller (agent/mcp_tools.py): over HTTP to the API's /mcp endpoint,
  with the signed attempt token. This is what the worker uses.
- DirectToolCaller (below): calls the same tool functions in-process, for tests
  and the dev review-now endpoint. Same scoping: always this one attempt.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, AbstractContextManager
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from caseloop.agent.loop import AgentRun, ToolCaller, run_agent
from caseloop.agent.model import ModelClient, ToolSpec
from caseloop.agent.prompts import SYSTEM_PROMPT, TASK
from caseloop.apps.mcp.server import build_mcp_server
from caseloop.domain.errors import DomainError
from caseloop.domain.review import tools
from caseloop.domain.review.attempts import record_agent_run, start_attempt
from caseloop.domain.review.publish import PublishResult, publish_attempt

SessionScope = Callable[[], AbstractContextManager[Session]]
ToolCallerFactory = Callable[[uuid.UUID], AbstractAsyncContextManager[ToolCaller]]

DEFAULT_ATTEMPT_TIMEOUT_S = 300.0


@dataclass
class ReviewReport:
    skipped: bool  # the job was already final (duplicate message)
    attempt_id: uuid.UUID | None = None
    run: AgentRun | None = None
    publish: PublishResult | None = None


async def review_job(
    job_id: uuid.UUID,
    *,
    session_scope: SessionScope,
    model: ModelClient,
    tool_caller_for: ToolCallerFactory,
    worker_id: str = "local",
    max_tool_calls: int = 12,
    attempt_timeout_s: float = DEFAULT_ATTEMPT_TIMEOUT_S,
) -> ReviewReport:
    with session_scope() as s:
        started = start_attempt(s, job_id, worker_id)
    if started is None:
        return ReviewReport(skipped=True)

    async def agent() -> AgentRun:
        async with tool_caller_for(started.attempt_id) as caller:
            return await run_agent(model, caller, system=SYSTEM_PROMPT, task=TASK,
                                   max_tool_calls=max_tool_calls)

    run = await asyncio.wait_for(agent(), attempt_timeout_s)  # hard per-attempt limit
    with session_scope() as s:
        record_agent_run(s, started.attempt_id, model_id=model.model_id,
                         model_calls=run.model_calls, tool_calls=run.tool_calls,
                         input_tokens=run.input_tokens, output_tokens=run.output_tokens)
    with session_scope() as s:
        result = publish_attempt(s, started.attempt_id)
    return ReviewReport(skipped=False, attempt_id=started.attempt_id, run=run, publish=result)


# ------------------------------------------------------------ in-process tools

_SPECS: list[ToolSpec] | None = None


async def tool_specs() -> list[ToolSpec]:
    """The same names, descriptions and JSON schemas the MCP server publishes."""
    global _SPECS
    if _SPECS is None:
        listed = await build_mcp_server(lambda: None).list_tools()
        _SPECS = [ToolSpec(t.name, t.description or "", t.input_schema) for t in listed]
    return _SPECS


class DirectToolCaller:
    def __init__(self, session_scope: SessionScope, attempt_id: uuid.UUID):
        self._scope = session_scope
        self._attempt_id = attempt_id

    async def list_tools(self) -> list[ToolSpec]:
        return await tool_specs()

    async def call(self, name: str, args: dict[str, Any]) -> tuple[bool, Any]:
        fn = tools.ALL_TOOLS[name]
        params = set(inspect.signature(fn).parameters) - {"session", "attempt_id"}
        unknown = set(args) - params
        if unknown:
            return False, f"Unknown arguments {sorted(unknown)} for {name}."
        try:
            with self._scope() as s:
                return True, fn(s, self._attempt_id, **args)
        except DomainError as exc:
            return False, str(exc)
        except TypeError as exc:  # missing required argument
            return False, str(exc)


def direct_tools(session_scope: SessionScope) -> ToolCallerFactory:
    @contextlib.asynccontextmanager
    async def factory(attempt_id: uuid.UUID):
        yield DirectToolCaller(session_scope, attempt_id)

    return factory

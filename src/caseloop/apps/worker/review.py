"""One review, end to end: start an attempt, run the agent, publish (DESIGN.md C + D).

The RabbitMQ consumer (apps/worker/main.py) and the evaluation call review_job().

If the agent fails (model error, attempt timeout, tools unreachable, a bug),
review_job() does NOT raise: it records the failure with fail_attempt() and
returns a report whose `failure` says what happens next (retry, dead,
outdated). The worker turns that into a queue action. Errors outside the agent
(the database is down at start or publish) still propagate: the message is then
not acknowledged and RabbitMQ redelivers it.

Two ways for the agent to reach the tools:
- MCPToolCaller (agent/mcp_tools.py): over HTTP to the API's /mcp endpoint,
  with the signed attempt token. This is what the worker uses.
- DirectToolCaller (below): calls the same tool functions in-process, for tests
  and the evaluation. Same scoping: always this one attempt.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from contextlib import AbstractAsyncContextManager, AbstractContextManager
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from caseloop.agent.loop import AgentRun, ToolCaller, run_agent
from caseloop.agent.model import ModelClient, ModelError, ToolSpec
from caseloop.agent.prompts import SYSTEM_PROMPT, TASK
from caseloop.agent.replay import write_replay
from caseloop.apps.mcp.server import build_mcp_server
from caseloop.core.log import get_logger, log_context
from caseloop.domain.errors import DomainError
from caseloop.domain.review import tools
from caseloop.domain.review.attempts import record_agent_run, start_attempt
from caseloop.domain.review.failures import (
    MAX_ATTEMPTS,
    ErrorCategory,
    FailureResult,
    fail_attempt,
)
from caseloop.domain.review.publish import PublishResult, publish_attempt

SessionScope = Callable[[], AbstractContextManager[Session]]
ToolCallerFactory = Callable[[uuid.UUID], AbstractAsyncContextManager[ToolCaller]]

DEFAULT_ATTEMPT_TIMEOUT_S = 300.0
log = get_logger(__name__)


@dataclass
class ReviewReport:
    skipped: bool  # the job was already final (duplicate message)
    attempt_id: uuid.UUID | None = None
    run: AgentRun | None = None
    publish: PublishResult | None = None  # set when the agent finished
    failure: FailureResult | None = None  # set when the agent failed
    error: str | None = None
    error_category: str | None = None


def _transport_errors() -> tuple[type[BaseException], ...]:
    errs: list[type[BaseException]] = [ConnectionError]
    for mod in ("httpx", "httpx2"):
        try:
            errs.append(__import__(mod).TransportError)
        except (ImportError, AttributeError):
            pass
    try:
        from mcp.shared.exceptions import McpError

        errs.append(McpError)
    except ImportError:
        pass
    return tuple(errs)


_TRANSPORT_ERRORS = _transport_errors()


def classify(exc: BaseException) -> ErrorCategory:
    # The MCP client runs inside an anyio TaskGroup, which wraps errors in an
    # ExceptionGroup (e.g. "cannot connect to the API"). Look at what is inside.
    if isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        return classify(exc.exceptions[0])
    if isinstance(exc, ModelError):
        return ErrorCategory.MODEL
    if isinstance(exc, TimeoutError):
        return ErrorCategory.TIMEOUT
    if isinstance(exc, _TRANSPORT_ERRORS):
        return ErrorCategory.TOOLS
    return ErrorCategory.INTERNAL


def describe(exc: BaseException) -> str:
    """'Type: message' of the real error, not of an ExceptionGroup wrapped around it."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return f"{type(exc).__name__}: {exc}"


async def review_job(
    job_id: uuid.UUID,
    *,
    session_scope: SessionScope,
    model: ModelClient,
    tool_caller_for: ToolCallerFactory,
    worker_id: str = "local",
    max_tool_calls: int = 12,
    attempt_timeout_s: float = DEFAULT_ATTEMPT_TIMEOUT_S,
    replay_dir: str | None = None,
    redact: tuple[str, ...] = (),
) -> ReviewReport:
    """replay_dir: write replay/<attempt_id>.jsonl (also when the agent fails).
    redact: secret values that must never appear in the replay file."""
    with session_scope() as s:
        started = start_attempt(s, job_id, worker_id)
    if started is None:
        log.info("job_already_final", job_id=job_id)
        return ReviewReport(skipped=True)
    with log_context(job_id=job_id, case_id=started.case_id, version=started.case_version,
                     attempt_id=started.attempt_id):
        log.info("attempt_started", attempt_no=started.attempt_no, worker_id=worker_id,
                 model_id=model.model_id, agent_items=started.agent_items)
        if started.attempt_no > MAX_ATTEMPTS:
            report = _give_up(started, session_scope)  # before any model call
        else:
            report = await _run_attempt(started, job_id, session_scope=session_scope, model=model,
                                        tool_caller_for=tool_caller_for,
                                        max_tool_calls=max_tool_calls,
                                        attempt_timeout_s=attempt_timeout_s,
                                        replay_dir=replay_dir, redact=redact)
        r = report.run
        usage = dict(model_calls=r.model_calls, tool_calls=r.tool_calls,
                     input_tokens=r.input_tokens, output_tokens=r.output_tokens)
        if report.failure is not None:
            log.warning("attempt_failed", error_category=report.error_category,
                        outcome=str(report.failure.outcome),
                        failed_attempts=report.failure.failed_attempts, error=report.error, **usage)
        else:
            p = report.publish
            log.info("attempt_finished", outcome=str(p.outcome), run_status=str(r.status),
                     opened=p.opened, resolved=p.resolved, needs_human=p.needs_human, **usage)
        return report


def _give_up(started, session_scope: SessionScope) -> ReviewReport:
    """The job has started MAX_ATTEMPTS times without ever finishing: stop retrying.
    max_failures=0 makes this failure final (dead + needs_human, or outdated)."""
    message = f"gave up: {MAX_ATTEMPTS} attempts started and none finished"
    with session_scope() as s:
        failure = fail_attempt(s, started.attempt_id, ErrorCategory.INTERNAL, detail=message,
                               max_failures=0)
    return ReviewReport(skipped=False, attempt_id=started.attempt_id, run=AgentRun(),
                        failure=failure, error=message,
                        error_category=str(ErrorCategory.INTERNAL))


async def _run_attempt(started, job_id, *, session_scope, model, tool_caller_for, max_tool_calls,
                       attempt_timeout_s, replay_dir, redact) -> ReviewReport:
    run = AgentRun()
    started_at = datetime.now(UTC).isoformat()

    async def agent() -> AgentRun:
        async with tool_caller_for(started.attempt_id) as caller:
            return await run_agent(model, caller, system=SYSTEM_PROMPT, task=TASK,
                                   max_tool_calls=max_tool_calls, run=run)

    error: Exception | None = None
    try:
        await asyncio.wait_for(agent(), attempt_timeout_s)  # hard per-attempt limit
    except Exception as exc:  # not BaseException: a killed/cancelled worker just stops
        error = exc
    finally:
        if replay_dir:
            # Only a debugging aid: failing to save it (no permission, disk full) must not
            # throw away a finished review. It used to, and the job was retried forever.
            try:
                write_replay(replay_dir, attempt_id=started.attempt_id, job_id=job_id,
                             model_id=model.model_id, started_at=started_at, run=run,
                             error=error, secrets=redact)
            except Exception as exc:
                log.warning("replay_not_saved", error=describe(exc))

    with session_scope() as s:  # usage counts also for failed attempts (they cost money)
        record_agent_run(s, started.attempt_id, model_id=model.model_id,
                         model_calls=run.model_calls, tool_calls=run.tool_calls,
                         input_tokens=run.input_tokens, output_tokens=run.output_tokens)
    if error is not None:
        message = describe(error)
        category = classify(error)
        with session_scope() as s:
            failure = fail_attempt(s, started.attempt_id, category, detail=message)
        return ReviewReport(skipped=False, attempt_id=started.attempt_id, run=run,
                            failure=failure, error=message, error_category=str(category))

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

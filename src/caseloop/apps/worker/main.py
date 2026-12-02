"""The review worker: a RabbitMQ consumer (DESIGN.md C).

    uv run python -m caseloop.apps.worker.main
    docker compose up --scale worker=4

prefetch=1 and manual acks: a worker holds one message at a time, and the
message is acknowledged only AFTER the review's outcome is committed. If the
worker dies first, RabbitMQ redelivers the message to another worker (the
unacked delivery is the lease, DESIGN.md principle 4).

What happens to each message (review_job() does the database part):

| review outcome                          | queue action                         |
|-----------------------------------------|--------------------------------------|
| job already final (duplicate message)   | ack                                  |
| published / outdated / superseded       | ack                                  |
| failed, retry (failure 1 or 2)          | copy to retry queue, then ack        |
| failed, dead (failure 3)                | copy to DLQ, then ack                |
| failed, but the case moved on / ignored | ack                                  |
| malformed message                       | copy to DLQ, then ack                |
| error outside the agent (database down) | nack + requeue after a pause         |

A crash between "copy" and "ack" leaves two messages for the same job. That is
the usual duplicate case: the second attempt is superseded or skipped.

The agent reaches the tools over MCP (Streamable HTTP) at MCP_URL, with a token
signed for this one attempt.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import socket
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass

from aio_pika.abc import AbstractChannel, AbstractIncomingMessage
from pydantic import ValidationError
from sqlalchemy.orm import Session

from caseloop.agent.mcp_tools import MCPToolCaller
from caseloop.agent.model import ModelClient, build_model
from caseloop.apps.worker.review import ReviewReport, ToolCallerFactory, review_job
from caseloop.core import config
from caseloop.core.crash import MID_REVIEW_AFTER_TOOL_CALLS, crash_at, crash_point
from caseloop.core.log import get_logger, log_context, setup_logging
from caseloop.core.queue import Topology, connect, declare, job_message, raw_message
from caseloop.core.schemas import ReviewJobMessage
from caseloop.domain.review.failures import FailureOutcome
from caseloop.domain.review.scope import attempt_token

SessionScope = Callable[[], AbstractContextManager[Session]]
log = get_logger("caseloop.worker")
REQUEUE_PAUSE_S = 2.0


def mcp_tools(url: str) -> ToolCallerFactory:
    if crash_at() == "mid_review":
        return _crash_mid_review(lambda attempt_id: MCPToolCaller(url, attempt_token(attempt_id)))
    return lambda attempt_id: MCPToolCaller(url, attempt_token(attempt_id))


def _crash_mid_review(factory: ToolCallerFactory) -> ToolCallerFactory:
    """Failure tests (CRASH_AT=mid_review): die after the agent's 2nd tool call."""

    @contextlib.asynccontextmanager
    async def wrapped(attempt_id):
        async with factory(attempt_id) as caller:
            calls = 0
            original = caller.call

            async def call(name, args):
                nonlocal calls
                result = await original(name, args)
                calls += 1
                if calls >= MID_REVIEW_AFTER_TOOL_CALLS:
                    crash_point("mid_review")
                return result

            caller.call = call
            yield caller

    return wrapped


@dataclass
class Worker:
    session_scope: SessionScope
    model: ModelClient
    tool_caller_for: ToolCallerFactory
    channel: AbstractChannel
    topo: Topology = Topology()
    worker_id: str = f"{socket.gethostname()}-{os.getpid()}"
    in_flight: int = 0

    async def drain(self, timeout_s: float) -> bool:
        """Wait until the current review is done (for a graceful stop)."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        while self.in_flight and loop.time() < deadline:
            await asyncio.sleep(0.2)
        return self.in_flight == 0

    async def _copy_to(self, queue: str, msg: ReviewJobMessage, reason: str) -> None:
        # default exchange: routing key = queue name. Publisher confirms are on.
        await self.channel.default_exchange.publish(
            job_message(msg, headers={"x-reason": reason}), routing_key=queue)

    async def handle(self, message: AbstractIncomingMessage) -> ReviewReport | None:
        self.in_flight += 1
        try:
            return await self._handle(message)
        finally:
            self.in_flight -= 1

    async def _handle(self, message: AbstractIncomingMessage) -> ReviewReport | None:
        try:
            msg = ReviewJobMessage.from_bytes(message.body)
        except (ValidationError, ValueError) as exc:
            log.error("bad_message", error=str(exc)[:300], redelivered=message.redelivered)
            await self.channel.default_exchange.publish(
                raw_message(message.body, reason="malformed"), routing_key=self.topo.dlq)
            await message.ack()
            return None

        with log_context(job_id=msg.job_id, case_id=msg.case_id, version=msg.case_version):
            try:
                report = await review_job(
                    msg.job_id, session_scope=self.session_scope, model=self.model,
                    tool_caller_for=self.tool_caller_for, worker_id=self.worker_id,
                    max_tool_calls=config.MAX_TOOL_CALLS,
                    attempt_timeout_s=config.ATTEMPT_TIMEOUT_S, replay_dir=config.REPLAY_DIR,
                    redact=tuple(v for v in (config.GEMINI_API_KEY,
                                             config.ATTEMPT_TOKEN_SECRET) if v))
            except Exception as exc:  # outside the agent: the database, most likely
                log.error("review_crashed", error=f"{type(exc).__name__}: {exc}", exc_info=True)
                await asyncio.sleep(REQUEUE_PAUSE_S)
                await message.nack(requeue=True)
                return None

            failure = report.failure
            if failure is not None and failure.outcome == FailureOutcome.RETRY:
                queue = self.topo.retry_queue(failure.failed_attempts)
                await self._copy_to(queue, msg, report.error_category or "failed")
                log.info("job_retry_scheduled", queue=queue,
                         failed_attempts=failure.failed_attempts)
            elif failure is not None and failure.outcome == FailureOutcome.DEAD:
                await self._copy_to(self.topo.dlq, msg, report.error_category or "failed")
                log.warning("job_dead_lettered", failed_attempts=failure.failed_attempts)
            if not report.skipped:
                crash_point("after_commit_before_ack")
            await message.ack()  # only after the outcome is committed (and copied)
            return report


async def run(session_scope: SessionScope, model: ModelClient, tool_caller_for: ToolCallerFactory,
              *, topo: Topology = Topology(), stop: asyncio.Event | None = None) -> None:
    stop = stop or asyncio.Event()
    connection = await connect(config.RABBITMQ_URL)
    async with connection:
        channel = await connection.channel(publisher_confirms=True)
        await channel.set_qos(prefetch_count=1)
        await declare(channel, topo)
        worker = Worker(session_scope, model, tool_caller_for, channel, topo)
        queue = await channel.get_queue(topo.jobs)
        tag = await queue.consume(worker.handle, no_ack=False)
        log.info("worker_started", worker_id=worker.worker_id, model_id=model.model_id,
                 queue=topo.jobs)
        await stop.wait()
        # Stop taking new messages, let the current review finish and be acked.
        # If it does not finish in time, closing the connection makes RabbitMQ
        # redeliver it (and a `docker kill` behaves the same way).
        await queue.cancel(tag)
        if not await worker.drain(config.ATTEMPT_TIMEOUT_S + 30):
            log.warning("worker_stop_timeout", in_flight=worker.in_flight)
    log.info("worker_stopped", worker_id=worker.worker_id)


def main() -> None:
    from caseloop.db.session import SessionLocal

    setup_logging(config.LOG_LEVEL)
    model = build_model(config.MODEL_BACKEND)

    async def _main():
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
        await run(SessionLocal, model, mcp_tools(config.MCP_URL), stop=stop)

    asyncio.run(_main())


if __name__ == "__main__":
    main()


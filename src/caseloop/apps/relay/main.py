"""The outbox relay: publishes outbox rows to RabbitMQ (DESIGN.md, Principles 3).

    uv run python -m caseloop.apps.relay.main

Each round, in ONE database transaction:
1. claim up to BATCH unpublished rows with FOR UPDATE SKIP LOCKED
   (several relays can run; each row is claimed by one of them at a time);
2. publish each as a persistent message and wait for the broker's confirm;
3. set published_at and commit.

If the relay dies between 2 and 3, the rows are still unpublished and are sent
again: at-least-once delivery. That duplicate is harmless: the message names
a job that is unique per case version, and a second attempt ends "superseded".
If the broker does not confirm, the transaction rolls back and the round is
retried after a pause.
"""

from __future__ import annotations

import asyncio
import contextlib
import signal
from collections.abc import Callable
from contextlib import AbstractContextManager

from aio_pika.abc import AbstractExchange
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from caseloop.core import config
from caseloop.core.crash import crash_point
from caseloop.core.log import get_logger, setup_logging
from caseloop.core.queue import ROUTING_KEY, Topology, connect, declare, job_message
from caseloop.core.schemas import ReviewJobMessage
from caseloop.db.models import OutboxEvent
from caseloop.domain.services.cases import OUTBOX_REVIEW_JOB

SessionScope = Callable[[], AbstractContextManager[Session]]
BATCH = 100
log = get_logger("caseloop.relay")


async def relay_once(session_scope: SessionScope, exchange: AbstractExchange,
                     batch: int = BATCH) -> int:
    """One round. Returns the number of rows published."""
    with session_scope() as s:
        try:
            rows = s.scalars(
                select(OutboxEvent).where(OutboxEvent.published_at.is_(None))
                .order_by(OutboxEvent.id).limit(batch)
                .with_for_update(skip_locked=True)
            ).all()
            for row in rows:
                if row.event_type != OUTBOX_REVIEW_JOB:
                    log.error("outbox_unknown_event", outbox_id=row.id, event_type=row.event_type)
                else:
                    msg = ReviewJobMessage.model_validate(row.payload)
                    # publisher confirms: returns only once the broker has the message
                    await exchange.publish(job_message(msg, message_id=f"outbox-{row.id}"),
                                           routing_key=ROUTING_KEY, mandatory=True)
                    log.info("job_published", outbox_id=row.id, job_id=msg.job_id,
                             case_id=msg.case_id, version=msg.case_version)
                    crash_point("relay_after_publish")  # failure tests only
                row.published_at = func.now()
            s.commit()
            return len(rows)
        except BaseException:
            s.rollback()
            raise


async def run(session_scope: SessionScope, *, poll_s: float = 0.5,
              topo: Topology = Topology(), stop: asyncio.Event | None = None) -> None:
    stop = stop or asyncio.Event()
    connection = await connect(config.RABBITMQ_URL)
    async with connection:
        channel = await connection.channel(publisher_confirms=True)
        exchange = await declare(channel, topo)
        log.info("relay_started", exchange=topo.exchange)
        while not stop.is_set():
            try:
                sent = await relay_once(session_scope, exchange)
            except Exception as exc:  # broker or database hiccup: pause and try again
                log.error("relay_round_failed", error=f"{type(exc).__name__}: {exc}")
                sent = 0
                await asyncio.sleep(min(5.0, poll_s * 10))
            if sent < BATCH:  # caught up: wait for new rows
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), poll_s)
    log.info("relay_stopped")


def main() -> None:
    from caseloop.db.session import SessionLocal

    setup_logging(config.LOG_LEVEL)

    async def _main():
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
        await run(SessionLocal, poll_s=config.RELAY_POLL_S, stop=stop)

    asyncio.run(_main())


if __name__ == "__main__":
    main()

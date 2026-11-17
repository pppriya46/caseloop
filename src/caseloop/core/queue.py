"""RabbitMQ topology shared by the relay and the worker (DESIGN.md C, "On failure").

    relay ──► exchange "caseloop.jobs" ──(review_job)──► queue "review_jobs" ──► workers
                     ▲
                     │ dead-lettered back when the TTL expires
    worker ──► "review_jobs.retry.1" (TTL 5 s)    after the 1st failure
           ──► "review_jobs.retry.2" (TTL 30 s)   after the 2nd failure
           ──► "review_jobs.dlq"                  after the 3rd failure, or a malformed message

Retry queues have no consumers: a message waits there for its TTL, then RabbitMQ
dead-letters it to the exchange, which routes it back to "review_jobs". One
queue per delay avoids head-of-line blocking (all messages in a queue share a TTL).

Everything is durable and messages are persistent, so a broker restart loses
nothing. The relay publishes with publisher confirms; the worker acks manually.
`prefix` gives tests their own isolated set of queues.
"""

from __future__ import annotations

from dataclasses import dataclass

import aio_pika
from aio_pika import DeliveryMode, ExchangeType, Message
from aio_pika.abc import AbstractChannel, AbstractExchange

from caseloop.core.schemas import ReviewJobMessage

ROUTING_KEY = "review_job"
RETRY_DELAYS_S: tuple[float, ...] = (5.0, 30.0)  # one per retry; MAX_FAILURES - 1 of them


@dataclass(frozen=True)
class Topology:
    prefix: str = ""
    retry_delays_s: tuple[float, ...] = RETRY_DELAYS_S

    @property
    def exchange(self) -> str:
        return f"{self.prefix}caseloop.jobs"

    @property
    def jobs(self) -> str:
        return f"{self.prefix}review_jobs"

    @property
    def dlq(self) -> str:
        return f"{self.prefix}review_jobs.dlq"

    def retry_queue(self, failures: int) -> str:
        """The retry queue after `failures` failures (1-based); later ones reuse the last delay."""
        n = min(max(failures, 1), len(self.retry_delays_s))
        return f"{self.prefix}review_jobs.retry.{n}"

    @property
    def all_queues(self) -> list[str]:
        return [self.jobs, self.dlq] + [self.retry_queue(n)
                                        for n in range(1, len(self.retry_delays_s) + 1)]


async def declare(channel: AbstractChannel, topo: Topology) -> AbstractExchange:
    """Idempotent: safe to call from every relay and worker at startup."""
    exchange = await channel.declare_exchange(topo.exchange, ExchangeType.DIRECT, durable=True)
    jobs = await channel.declare_queue(topo.jobs, durable=True)
    await jobs.bind(exchange, routing_key=ROUTING_KEY)
    await channel.declare_queue(topo.dlq, durable=True)
    for n, delay in enumerate(topo.retry_delays_s, start=1):
        await channel.declare_queue(topo.retry_queue(n), durable=True, arguments={
            "x-message-ttl": int(delay * 1000),
            "x-dead-letter-exchange": topo.exchange,
            "x-dead-letter-routing-key": ROUTING_KEY,
        })
    return exchange


def job_message(msg: ReviewJobMessage, *, message_id: str | None = None,
                headers: dict | None = None) -> Message:
    return Message(msg.to_bytes(), content_type="application/json",
                   delivery_mode=DeliveryMode.PERSISTENT, message_id=message_id,
                   headers=headers or {})


def raw_message(body: bytes, *, reason: str) -> Message:
    """For the DLQ: keep a body we could not parse exactly as it arrived."""
    return Message(body, delivery_mode=DeliveryMode.PERSISTENT, headers={"x-reason": reason})


async def connect(url: str) -> aio_pika.abc.AbstractRobustConnection:
    """A robust connection reconnects by itself; heartbeats stay at the default."""
    return await aio_pika.connect_robust(url)

"""Relay and worker against the real RabbitMQ from docker compose (fake model, no network model).

Each test declares its own prefixed queues (short retry delays) and deletes them.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid

import pytest
import pytest_asyncio

from caseloop.agent.fake import FakeModel
from caseloop.agent.model import ModelError
from caseloop.apps.relay.main import relay_once
from caseloop.apps.worker.main import Worker
from caseloop.apps.worker.review import direct_tools
from caseloop.core import config
from caseloop.core.queue import ROUTING_KEY, Topology, connect, declare, job_message, raw_message
from caseloop.core.schemas import ReviewJobMessage
from caseloop.db.models import Case, OutboxEvent, ReviewJob
from caseloop.domain.services.cases import create_case

from .conftest import DEMO_FORM, demo_file

pytestmark = pytest.mark.asyncio


class AlwaysFails:
    model_id = "always-fails"

    def start(self, *args):
        class Session:
            async def send(self, results):
                raise ModelError("Gemini error 503 UNAVAILABLE")
        return Session()


@pytest_asyncio.fixture
async def rabbit():
    try:
        connection = await asyncio.wait_for(connect(config.RABBITMQ_URL), 5)
    except Exception as exc:  # pragma: no cover
        pytest.skip(f"RabbitMQ not reachable: {exc}")
    topo = Topology(prefix=f"test-{uuid.uuid4().hex[:8]}.", retry_delays_s=(0.2, 0.2))
    channel = await connection.channel(publisher_confirms=True)
    exchange = await declare(channel, topo)
    try:
        yield channel, exchange, topo
    finally:
        for name in topo.all_queues:
            await channel.queue_delete(name)
        await channel.exchange_delete(topo.exchange)
        await connection.close()


async def get(channel, queue_name, timeout=3.0, ack=False):
    queue = await channel.get_queue(queue_name, ensure=False)
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        message = await queue.get(no_ack=ack, fail=False)
        if message is not None:
            return message
        await asyncio.sleep(0.05)
    return None


def new_case(db, storage, reviewer):
    return create_case(db, storage, owner_id=reviewer.id, application_fields=DEMO_FORM, files=[
        demo_file("photo_id", "v1_photo_id.pdf"),
        demo_file("bank_statement", "v1_bank_statement.pdf"),
    ])


def worker(db, channel, topo, model):
    scope = lambda: contextlib.nullcontext(db)  # noqa: E731
    return Worker(scope, model, direct_tools(scope), channel, topo, worker_id="test-worker")


async def test_relay_publishes_each_outbox_row_once(rabbit, seeded, storage, reviewer):
    channel, exchange, topo = rabbit
    db = seeded
    v1 = new_case(db, storage, reviewer)
    scope = lambda: contextlib.nullcontext(db)  # noqa: E731

    assert await relay_once(scope, exchange) == 1
    assert await relay_once(scope, exchange) == 0  # already published

    message = await get(channel, topo.jobs, ack=True)
    body = ReviewJobMessage.from_bytes(message.body)
    assert (body.job_id, body.case_version) == (v1.job_id, 1)
    assert message.delivery_mode == 2  # persistent
    row = db.query(OutboxEvent).one()
    assert row.published_at is not None


async def test_worker_reviews_and_acks(rabbit, seeded, storage, reviewer):
    channel, exchange, topo = rabbit
    db = seeded
    v1 = new_case(db, storage, reviewer)
    msg = ReviewJobMessage(job_id=v1.job_id, case_id=v1.case_id, case_version=1)
    await exchange.publish(job_message(msg), routing_key=ROUTING_KEY)
    await exchange.publish(job_message(msg), routing_key=ROUTING_KEY)  # a duplicate delivery

    w = worker(db, channel, topo, FakeModel())
    report = await w.handle(await get(channel, topo.jobs))
    assert report.publish.outcome == "published" and report.publish.opened == ["address_match"]
    again = await w.handle(await get(channel, topo.jobs))
    assert again.skipped  # duplicate: acked, nothing changes
    assert db.get(ReviewJob, v1.job_id).status == "published"
    assert await get(channel, topo.jobs, timeout=0.3) is None  # both acked


async def test_failures_retry_then_dead_letter(rabbit, seeded, storage, reviewer):
    channel, exchange, topo = rabbit
    db = seeded
    v1 = new_case(db, storage, reviewer)
    msg = ReviewJobMessage(job_id=v1.job_id, case_id=v1.case_id, case_version=1)
    await exchange.publish(job_message(msg), routing_key=ROUTING_KEY)
    w = worker(db, channel, topo, AlwaysFails())

    outcomes = []
    for _ in range(3):
        message = await get(channel, topo.jobs)  # 2nd and 3rd come back from a retry queue
        assert message is not None, f"no message after {outcomes}"
        report = await w.handle(message)
        outcomes.append(str(report.failure.outcome))
    assert outcomes == ["retry", "retry", "dead"]

    dead = await get(channel, topo.dlq, ack=True)
    assert ReviewJobMessage.from_bytes(dead.body).job_id == v1.job_id
    assert dead.headers["x-reason"] == "model"
    assert db.get(ReviewJob, v1.job_id).status == "dead"
    assert db.get(Case, v1.case_id).status == "needs_human"
    assert await get(channel, topo.jobs, timeout=0.5) is None  # nothing left to process


async def test_malformed_message_goes_to_the_dlq(rabbit, seeded):
    channel, exchange, topo = rabbit
    await exchange.publish(raw_message(b'{"job_id": "not-a-uuid"}', reason="test"),
                           routing_key=ROUTING_KEY)
    w = worker(seeded, channel, topo, FakeModel())
    assert await w.handle(await get(channel, topo.jobs)) is None
    dead = await get(channel, topo.dlq, ack=True)
    assert json.loads(dead.body) == {"job_id": "not-a-uuid"}
    assert dead.headers["x-reason"] == "malformed"


# ------------------------------------------------------------ crash points (CRASH_AT)


class Crashed(BaseException):
    """Stands in for os._exit: the process would be gone at this point."""


@pytest.fixture
def crash_at(monkeypatch):
    from caseloop.core import crash

    def fake_exit(code):
        raise Crashed

    monkeypatch.setattr(crash.os, "_exit", fake_exit)
    return lambda point: monkeypatch.setattr(config, "CRASH_AT", point)


async def test_relay_crash_after_publish_gives_a_harmless_duplicate(
        rabbit, crash_at, seeded, storage, reviewer):
    channel, exchange, topo = rabbit
    db = seeded
    v1 = new_case(db, storage, reviewer)
    scope = lambda: contextlib.nullcontext(db)  # noqa: E731

    crash_at("relay_after_publish")
    with pytest.raises(Crashed):
        await relay_once(scope, exchange)
    assert db.query(OutboxEvent).one().published_at is None  # never recorded as sent
    crash_at(None)
    assert await relay_once(scope, exchange) == 1  # the restarted relay sends it again

    w = worker(db, channel, topo, FakeModel())
    first = await w.handle(await get(channel, topo.jobs))
    second = await w.handle(await get(channel, topo.jobs))
    assert first.publish.outcome == "published" and second.skipped
    assert db.query(ReviewJob).filter_by(case_id=v1.case_id).count() == 1


async def test_worker_crash_after_commit_before_ack_is_skipped_on_redelivery(
        rabbit, crash_at, seeded, storage, reviewer):
    channel, exchange, topo = rabbit
    db = seeded
    v1 = new_case(db, storage, reviewer)
    msg = ReviewJobMessage(job_id=v1.job_id, case_id=v1.case_id, case_version=1)
    await exchange.publish(job_message(msg), routing_key=ROUTING_KEY)

    crash_at("after_commit_before_ack")
    message = await get(channel, topo.jobs)
    with pytest.raises(Crashed):
        await worker(db, channel, topo, FakeModel()).handle(message)
    assert db.get(ReviewJob, v1.job_id).status == "published"  # committed before the crash
    await message.nack(requeue=True)  # what RabbitMQ does when the connection drops

    crash_at(None)
    again = await get(channel, topo.jobs)
    assert again.redelivered
    assert (await worker(db, channel, topo, FakeModel()).handle(again)).skipped
    from caseloop.db.models import ReviewAttempt
    assert db.query(ReviewAttempt).filter_by(job_id=v1.job_id).count() == 1


async def test_worker_crash_mid_review_is_retried_and_never_published(
        rabbit, crash_at, seeded, storage, reviewer):
    from caseloop.apps.worker.main import _crash_mid_review
    from caseloop.db.models import ReviewAttempt
    from caseloop.domain.invariants import check_invariants

    channel, exchange, topo = rabbit
    db = seeded
    v1 = new_case(db, storage, reviewer)
    msg = ReviewJobMessage(job_id=v1.job_id, case_id=v1.case_id, case_version=1)
    await exchange.publish(job_message(msg), routing_key=ROUTING_KEY)

    crash_at("mid_review")
    scope = lambda: contextlib.nullcontext(db)  # noqa: E731
    crashing = Worker(scope, FakeModel(), _crash_mid_review(direct_tools(scope)), channel, topo)
    message = await get(channel, topo.jobs)
    with pytest.raises(Crashed):
        await crashing.handle(message)
    await message.nack(requeue=True)

    crash_at(None)
    report = await worker(db, channel, topo, FakeModel()).handle(await get(channel, topo.jobs))
    assert report.publish.outcome == "published"
    statuses = sorted(a.status for a in db.query(ReviewAttempt).filter_by(job_id=v1.job_id))
    assert statuses == ["abandoned", "published"]  # the half-done attempt never publishes
    broken = [r.name for r in check_invariants(db, [v1.case_id]) if not r.passed]
    assert broken == ["outbox_drained"]  # only because this test skipped the relay

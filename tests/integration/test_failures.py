"""The attempt failure path (DESIGN.md C, "On failure"): retry, dead, outdated, ignored."""

from __future__ import annotations

import asyncio
import contextlib

from sqlalchemy import select

from caseloop.agent.model import ModelError
from caseloop.apps.worker.review import classify, direct_tools, review_job
from caseloop.db.models import Case, CaseEvent, ReviewAttempt, ReviewJob
from caseloop.domain.review.attempts import start_attempt
from caseloop.domain.review.failures import MAX_FAILURES, fail_attempt
from caseloop.domain.review.publish import publish_attempt
from caseloop.domain.services.cases import create_case, upload_documents

from .conftest import DEMO_FORM, demo_file


def new_case(db, storage, reviewer):
    return create_case(db, storage, owner_id=reviewer.id, application_fields=DEMO_FORM, files=[
        demo_file("photo_id", "v1_photo_id.pdf"),
        demo_file("bank_statement", "v1_bank_statement.pdf"),
    ])


def events(db, case_id):
    return [e.event_type for e in db.scalars(
        select(CaseEvent).where(CaseEvent.case_id == case_id).order_by(CaseEvent.created_at,
                                                                       CaseEvent.id))]


def test_three_failures_make_the_job_dead(seeded, storage, reviewer):
    db = seeded
    v1 = new_case(db, storage, reviewer)
    outcomes = []
    for _ in range(MAX_FAILURES):
        started = start_attempt(db, v1.job_id, "w1")
        outcomes.append(fail_attempt(db, started.attempt_id, "model", detail="503").outcome)
    assert outcomes == ["retry", "retry", "dead"]

    job = db.get(ReviewJob, v1.job_id)
    assert (job.status, job.failed_attempts) == ("dead", 3)
    assert db.get(Case, v1.case_id).status == "needs_human"
    assert events(db, v1.case_id)[-2:] == ["review_dead", "case_needs_human"]
    assert start_attempt(db, v1.job_id, "w1") is None  # a redelivered message does nothing


def test_failure_after_a_newer_upload_ends_outdated_without_retry(seeded, storage, reviewer):
    db = seeded
    v1 = new_case(db, storage, reviewer)
    started = start_attempt(db, v1.job_id, "w1")
    upload_documents(db, storage, case_id=v1.case_id, reviewer_id=reviewer.id,
                     files=[demo_file("bank_statement", "v2_bank_statement_corrected.pdf")])

    r = fail_attempt(db, started.attempt_id, "timeout")
    assert r.outcome == "outdated" and r.failed_attempts == 0
    assert db.get(ReviewJob, v1.job_id).status == "outdated"
    assert db.get(Case, v1.case_id).status == "open"  # an old version never needs a human
    assert events(db, v1.case_id)[-1] == "review_outdated"


def test_failure_of_a_duplicate_attempt_is_not_counted(seeded, storage, reviewer):
    """Two workers got the same job; one published. The other's failure changes nothing."""
    db = seeded
    v1 = new_case(db, storage, reviewer)
    a = start_attempt(db, v1.job_id, "w1")
    b = start_attempt(db, v1.job_id, "w2")
    publish_attempt(db, a.attempt_id)

    r = fail_attempt(db, b.attempt_id, "model")
    assert r.outcome == "ignored"
    job = db.get(ReviewJob, v1.job_id)
    assert (job.status, job.failed_attempts) == ("published", 0)
    assert db.get(ReviewAttempt, b.attempt_id).status in ("abandoned", "superseded")
    assert fail_attempt(db, b.attempt_id, "model").outcome == "ignored"  # idempotent


def test_attempt_timeout_is_a_timeout_failure(seeded, storage, reviewer):
    class Hangs:
        model_id = "hangs"

        def start(self, *a):
            class S:
                async def send(self, results):
                    await asyncio.sleep(10)
            return S()

    db = seeded
    v1 = new_case(db, storage, reviewer)
    scope = lambda: contextlib.nullcontext(db)  # noqa: E731
    report = asyncio.run(review_job(v1.job_id, session_scope=scope, model=Hangs(),
                                    tool_caller_for=direct_tools(scope), attempt_timeout_s=0.2))
    assert report.failure.outcome == "retry"
    assert db.get(ReviewAttempt, report.attempt_id).error_category == "timeout"


def test_classify():
    assert classify(ModelError("x")) == "model"
    assert classify(TimeoutError()) == "timeout"
    assert classify(ConnectionError()) == "tools"
    assert classify(KeyError("bug")) == "internal"
    # the MCP client wraps "API not reachable" in an ExceptionGroup
    import httpx

    wrapped = ExceptionGroup("unhandled errors in a TaskGroup", [httpx.ConnectError("refused")])
    assert classify(wrapped) == "tools"
    assert classify(ExceptionGroup("g", [ExceptionGroup("inner", [TimeoutError()])])) == "timeout"


def test_describe_shows_the_real_error_not_the_wrapper():
    from caseloop.apps.worker.review import describe

    inner = ModelError("Gemini unreachable: ConnectError")
    wrapped = ExceptionGroup("unhandled errors in a TaskGroup", [ExceptionGroup("g", [inner])])
    assert describe(wrapped) == "ModelError: Gemini unreachable: ConnectError"
    assert describe(KeyError("bug")) == "KeyError: 'bug'"

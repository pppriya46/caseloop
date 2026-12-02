"""The invariant checker: passes on healthy data, catches each kind of breakage."""

from __future__ import annotations

import asyncio
import contextlib

from caseloop.agent.fake import FakeModel
from caseloop.apps.worker.review import direct_tools, review_job
from caseloop.db.models import Case, ReviewAttempt
from caseloop.domain.invariants import check_invariants, in_progress
from caseloop.domain.review.attempts import start_attempt
from caseloop.domain.review.failures import MAX_FAILURES, fail_attempt
from caseloop.domain.services.cases import create_case, upload_documents

from .conftest import DEMO_FORM, demo_file


def new_case(db, storage, reviewer):
    return create_case(db, storage, owner_id=reviewer.id, application_fields=DEMO_FORM, files=[
        demo_file("photo_id", "v1_photo_id.pdf"),
        demo_file("bank_statement", "v1_bank_statement.pdf"),
    ])


def review(db, job_id):
    scope = lambda: contextlib.nullcontext(db)  # noqa: E731
    return asyncio.run(review_job(job_id, session_scope=scope, model=FakeModel(),
                                  tool_caller_for=direct_tools(scope)))


def failing(results):
    return {r.name: r.examples for r in results if not r.passed}


def mark_outbox_sent(db):
    from sqlalchemy import text
    db.execute(text("UPDATE outbox_events SET published_at = now() WHERE published_at IS NULL"))


def test_healthy_case_passes_everything(seeded, storage, reviewer):
    db = seeded
    v1 = new_case(db, storage, reviewer)
    review(db, v1.job_id)
    v2 = upload_documents(db, storage, case_id=v1.case_id, reviewer_id=reviewer.id,
                          files=[demo_file("bank_statement", "v2_bank_statement_corrected.pdf")])
    review(db, v2.job_id)
    mark_outbox_sent(db)  # in these tests there is no relay
    assert in_progress(db, [v1.case_id]) == 0
    results = check_invariants(db, [v1.case_id])
    assert failing(results) == {}
    assert len(results) == 10


def test_review_in_progress_is_not_quiet(seeded, storage, reviewer):
    db = seeded
    v1 = new_case(db, storage, reviewer)
    assert in_progress(db, [v1.case_id]) == 2  # a queued job and an unsent outbox row
    assert "every_job_final" in failing(check_invariants(db, [v1.case_id]))
    names = {r.name for r in check_invariants(db, [v1.case_id], quiet=False)}
    assert "every_job_final" not in names  # skipped while things are in progress


def test_killed_worker_then_dead_job_leaves_no_running_attempt(seeded, storage, reviewer):
    """Worker 1 dies mid-review (its attempt stays 'running'); the redelivered message
    then fails 3 times and the job ends 'dead'. The killed attempt must not stay running."""
    db = seeded
    v1 = new_case(db, storage, reviewer)
    killed = start_attempt(db, v1.job_id, "worker-1")
    for _ in range(MAX_FAILURES):
        a = start_attempt(db, v1.job_id, "worker-2")
        fail_attempt(db, a.attempt_id, "model")
    mark_outbox_sent(db)
    assert db.get(ReviewAttempt, killed.attempt_id).status == "abandoned"
    assert failing(check_invariants(db, [v1.case_id])) == {}


def test_killed_worker_then_newer_upload_leaves_no_running_attempt(seeded, storage, reviewer):
    db = seeded
    v1 = new_case(db, storage, reviewer)
    killed = start_attempt(db, v1.job_id, "worker-1")
    second = start_attempt(db, v1.job_id, "worker-2")
    upload_documents(db, storage, case_id=v1.case_id, reviewer_id=reviewer.id,
                     files=[demo_file("bank_statement", "v2_bank_statement_corrected.pdf")])
    from caseloop.domain.review.publish import publish_attempt
    assert publish_attempt(db, second.attempt_id).outcome == "outdated"
    assert db.get(ReviewAttempt, killed.attempt_id).status == "abandoned"


def test_checker_catches_a_corrupted_current_review(seeded, storage, reviewer):
    """If anything ever made an older review current again, the checker says so."""
    db = seeded
    v1 = new_case(db, storage, reviewer)
    r1 = review(db, v1.job_id)
    v2 = upload_documents(db, storage, case_id=v1.case_id, reviewer_id=reviewer.id,
                          files=[demo_file("bank_statement", "v2_bank_statement_corrected.pdf")])
    review(db, v2.job_id)
    mark_outbox_sent(db)
    db.get(Case, v1.case_id).current_review_id = r1.attempt_id  # simulate the bug
    db.flush()
    assert set(failing(check_invariants(db, [v1.case_id]))) == {"current_review_is_newest"}

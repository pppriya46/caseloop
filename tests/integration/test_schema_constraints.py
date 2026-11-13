"""The database must block the bad states DESIGN.md relies on it to block."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from caseloop.db.models import (
    ApprovedTask,
    AttemptStatus,
    Case,
    CaseIssue,
    CaseVersion,
    Checklist,
    JobStatus,
    ProposalStatus,
    ReviewAttempt,
    ReviewJob,
    Reviewer,
    TaskProposal,
)


@pytest.fixture
def world(db):
    """A minimal case with one published review and one open issue."""
    reviewer = Reviewer(name="Test Reviewer", token_hash=uuid.uuid4().hex)
    checklist = Checklist(version=f"test_{uuid.uuid4().hex[:8]}", content={}, content_sha256="0" * 64)
    db.add_all([reviewer, checklist])
    db.flush()

    case = Case(owner_id=reviewer.id)
    db.add(case)
    db.flush()
    db.add(CaseVersion(case_id=case.id, version=1, checklist_version=checklist.version,
                       application_fields={}))
    db.flush()

    job = ReviewJob(case_id=case.id, case_version=1, status=JobStatus.RUNNING)
    db.add(job)
    db.flush()
    attempt = ReviewAttempt(job_id=job.id, attempt_no=1, worker_id="w1",
                            status=AttemptStatus.PUBLISHED)
    db.add(attempt)
    db.flush()

    # Circular pointers: case -> review, job -> published attempt.
    case.current_review_id = attempt.id
    job.published_attempt_id = attempt.id
    job.status = JobStatus.PUBLISHED

    issue = CaseIssue(case_id=case.id, issue_key="k" * 64, checklist_item="address_match",
                      issue_type="conflict", field="address",
                      first_seen_review_id=attempt.id, last_seen_review_id=attempt.id)
    db.add(issue)
    db.flush()
    return {"reviewer": reviewer, "case": case, "job": job, "attempt": attempt, "issue": issue}


def _expect_integrity_error(db, obj):
    db.add(obj)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_world_is_valid(world):
    assert world["case"].current_review_id == world["attempt"].id
    assert world["job"].published_attempt_id == world["attempt"].id


def test_duplicate_job_for_same_version_is_blocked(db, world):
    _expect_integrity_error(db, ReviewJob(case_id=world["case"].id, case_version=1))


def test_job_for_missing_version_is_blocked(db, world):
    _expect_integrity_error(db, ReviewJob(case_id=world["case"].id, case_version=99))


def test_duplicate_attempt_number_is_blocked(db, world):
    _expect_integrity_error(
        db, ReviewAttempt(job_id=world["job"].id, attempt_no=1, worker_id="w2")
    )


def test_duplicate_issue_key_is_blocked(db, world):
    w = world
    _expect_integrity_error(db, CaseIssue(
        case_id=w["case"].id, issue_key="k" * 64, checklist_item="address_match",
        issue_type="conflict", field="address",
        first_seen_review_id=w["attempt"].id, last_seen_review_id=w["attempt"].id))


def _proposal(w, status=ProposalStatus.ACTIVE):
    return TaskProposal(case_id=w["case"].id, issue_id=w["issue"].id, text="Ask about address",
                        status=status, created_review_id=w["attempt"].id,
                        last_affirmed_review_id=w["attempt"].id)


def test_second_live_proposal_for_same_issue_is_blocked(db, world):
    db.add(_proposal(world))
    db.flush()
    _expect_integrity_error(db, _proposal(world))


def test_new_proposal_allowed_after_previous_withdrawn(db, world):
    db.add(_proposal(world, status=ProposalStatus.WITHDRAWN))
    db.flush()
    db.add(_proposal(world))
    db.flush()  # must not raise


def test_double_approval_is_blocked(db, world):
    proposal = _proposal(world)
    db.add(proposal)
    db.flush()
    approve = lambda: ApprovedTask(proposal_id=proposal.id, approved_by=world["reviewer"].id,  # noqa: E731
                                   approved_review_id=world["attempt"].id)
    db.add(approve())
    db.flush()
    _expect_integrity_error(db, approve())


def test_unknown_status_is_blocked(db, world):
    db.execute(text("SAVEPOINT s"))
    with pytest.raises(IntegrityError):
        db.execute(text("UPDATE review_jobs SET status = 'banana' WHERE id = :id"),
                   {"id": world["job"].id})
    db.rollback()

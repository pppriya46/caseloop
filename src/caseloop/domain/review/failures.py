"""The attempt failure path (DESIGN.md C, "On failure").

One transaction, with the same lock order as publish (case, then job):

- The attempt is no longer running (it was superseded, abandoned or already
  failed) or the job is already final -> nothing is counted: IGNORED.
- The case moved on to a newer version -> retrying cannot publish anything
  (publish would mark it outdated), so the job and attempt end "outdated" now,
  with a review_outdated event: OUTDATED. No retry, no model spend.
- Otherwise the attempt is "failed" and the job's failed_attempts goes up.
  Below MAX_FAILURES the job goes back to "queued": RETRY (the worker puts the
  message on the retry queue). At MAX_FAILURES the job is "dead", the case
  needs a human, and review_dead is written: DEAD (the message goes to the DLQ).

The caller decides what to do with the queue message from the outcome; this
module never touches RabbitMQ.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from caseloop.db.models import (
    JOB_FINAL,
    AttemptStatus,
    Case,
    CaseStatus,
    EventType,
    JobStatus,
    ReviewAttempt,
    ReviewJob,
)
from caseloop.domain.errors import NotFound
from caseloop.domain.review.attempts import abandon_other_attempts
from caseloop.domain.events import add_event

MAX_FAILURES = 3
# A crash outside the agent, or a killed worker, never reaches fail_attempt(), so it is not
# counted in failed_attempts and RabbitMQ redelivers the job. This caps how often one job
# can start at all. While the database is down no attempt can start, so outages don't count.
MAX_ATTEMPTS = 10


class ErrorCategory(StrEnum):
    TIMEOUT = "timeout"  # the whole attempt ran past ATTEMPT_TIMEOUT_S
    MODEL = "model"  # model API error after retries, blocked response, budget cap
    TOOLS = "tools"  # could not reach the MCP tools (transport, auth)
    INTERNAL = "internal"  # anything else (a bug, the database)


class FailureOutcome(StrEnum):
    RETRY = "retry"
    DEAD = "dead"
    OUTDATED = "outdated"
    IGNORED = "ignored"


@dataclass(frozen=True)
class FailureResult:
    outcome: FailureOutcome
    failed_attempts: int
    case_id: uuid.UUID
    case_version: int


def _locked(session: Session, model, *where):
    return session.scalars(
        select(model).where(*where).with_for_update().execution_options(populate_existing=True)
    ).one()


def fail_attempt(
    session: Session,
    attempt_id: uuid.UUID,
    category: ErrorCategory | str,
    *,
    detail: str | None = None,
    max_failures: int = MAX_FAILURES,
) -> FailureResult:
    try:
        result = _fail(session, attempt_id, str(category), detail, max_failures)
        session.commit()
        return result
    except BaseException:
        session.rollback()
        raise


def _fail(session, attempt_id, category, detail, max_failures) -> FailureResult:
    attempt = session.get(ReviewAttempt, attempt_id)
    if attempt is None:
        raise NotFound(f"attempt {attempt_id} not found")
    job = session.get(ReviewJob, attempt.job_id)
    case = _locked(session, Case, Case.id == job.case_id)
    job = _locked(session, ReviewJob, ReviewJob.id == job.id)
    session.refresh(attempt)

    def result(outcome: FailureOutcome) -> FailureResult:
        return FailureResult(outcome, job.failed_attempts, case.id, job.case_version)

    if attempt.status != AttemptStatus.RUNNING or job.status in JOB_FINAL:
        if attempt.status == AttemptStatus.RUNNING:  # job finished elsewhere meanwhile
            attempt.status = AttemptStatus.SUPERSEDED
            attempt.finished_at = func.now()
        return result(FailureOutcome.IGNORED)

    attempt.status = AttemptStatus.FAILED
    attempt.error_category = category
    attempt.finished_at = func.now()
    payload = {"attempt_no": attempt.attempt_no, "error_category": category}
    if detail:
        payload["detail"] = detail[:500]

    if case.current_version != job.case_version:
        job.status = JobStatus.OUTDATED
        job.finished_at = func.now()
        abandon_other_attempts(session, job.id, keep=attempt.id)
        add_event(session, case.id, EventType.REVIEW_OUTDATED, case_version=job.case_version,
                  payload={**payload, "case_version_now": case.current_version})
        return result(FailureOutcome.OUTDATED)

    job.failed_attempts += 1
    if job.failed_attempts < max_failures:
        job.status = JobStatus.QUEUED
        return result(FailureOutcome.RETRY)

    job.status = JobStatus.DEAD
    job.finished_at = func.now()
    abandon_other_attempts(session, job.id, keep=attempt.id)
    add_event(session, case.id, EventType.REVIEW_DEAD, case_version=job.case_version,
              payload={**payload, "failed_attempts": job.failed_attempts})
    if case.status != CaseStatus.NEEDS_HUMAN:
        add_event(session, case.id, EventType.CASE_NEEDS_HUMAN, case_version=job.case_version,
                  payload={"reason": "review failed after all retries"})
    case.status = CaseStatus.NEEDS_HUMAN
    return result(FailureOutcome.DEAD)

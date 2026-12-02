"""Starting a review attempt (DESIGN.md C, steps 1-2).

The worker calls start_attempt() when a queue message arrives. If the job is
already final (a duplicate or redelivered message), it returns None and the
worker just acknowledges the message.

The deterministic checks run here, and their results and findings are staged
on the attempt straight away. The agent then only has to decide the
model_check items listed in StartedAttempt.agent_items.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from caseloop.db.models import JOB_FINAL, AttemptStatus, JobStatus, ReviewAttempt, ReviewJob
from caseloop.domain.errors import NotFound
from caseloop.domain.review.rules import run_rules
from caseloop.domain.review.snapshot import load_snapshot


@dataclass(frozen=True)
class StartedAttempt:
    attempt_id: uuid.UUID
    job_id: uuid.UUID
    case_id: uuid.UUID
    case_version: int
    attempt_no: int
    agent_items: list[str]


def check_entry(result: str, note: str | None, source: str) -> dict:
    """One value in review_attempts.check_results."""
    return {"result": str(result), "note": note, "source": source}


def start_attempt(session: Session, job_id: uuid.UUID, worker_id: str) -> StartedAttempt | None:
    try:
        job = session.scalars(
            select(ReviewJob).where(ReviewJob.id == job_id).with_for_update()
            .execution_options(populate_existing=True)
        ).one_or_none()
        if job is None:
            raise NotFound(f"review job {job_id} not found")
        if job.status in JOB_FINAL:
            session.commit()
            return None

        attempt_no = (session.scalar(
            select(func.max(ReviewAttempt.attempt_no)).where(ReviewAttempt.job_id == job_id)
        ) or 0) + 1
        snap = load_snapshot(session, job.case_id, job.case_version)
        rules = run_rules(snap.checklist, snap.application_fields, snap.documents)

        attempt = ReviewAttempt(
            id=uuid.uuid4(),
            job_id=job_id,
            attempt_no=attempt_no,
            worker_id=worker_id,
            status=AttemptStatus.RUNNING,
            staged_findings=[f.model_dump(mode="json") for f in rules.findings],
            staged_proposals=[],
            check_results={i: check_entry(c.result, c.note, "rule") for i, c in rules.checks.items()},
        )
        session.add(attempt)
        job.status = JobStatus.RUNNING
        session.commit()
    except BaseException:
        session.rollback()
        raise
    return StartedAttempt(attempt.id, job_id, job.case_id, job.case_version, attempt_no,
                          rules.agent_items)


def record_agent_run(
    session: Session,
    attempt_id: uuid.UUID,
    *,
    model_id: str,
    model_calls: int,
    tool_calls: int,
    input_tokens: int,
    output_tokens: int,
) -> None:
    """Save the agent's usage on the attempt (for the Phase 7 metrics). Only while running."""
    try:
        attempt = session.get(ReviewAttempt, attempt_id, with_for_update=True,
                               populate_existing=True)
        if attempt is not None and attempt.status == AttemptStatus.RUNNING:
            attempt.model_id = model_id
            attempt.model_calls = model_calls
            attempt.tool_calls = tool_calls
            attempt.input_tokens = input_tokens
            attempt.output_tokens = output_tokens
        session.commit()
    except BaseException:
        session.rollback()
        raise


def abandon_other_attempts(session: Session, job_id: uuid.UUID, keep: uuid.UUID) -> None:
    """When a job ends (published, outdated or dead), any other attempt of it that is
    still 'running' (e.g. from a killed worker) can never finish: mark it abandoned.
    Call inside the transaction that ends the job, holding the job lock."""
    session.execute(
        update(ReviewAttempt)
        .where(ReviewAttempt.job_id == job_id, ReviewAttempt.id != keep,
               ReviewAttempt.status == AttemptStatus.RUNNING)
        .values(status=AttemptStatus.ABANDONED, finished_at=func.now())
    )

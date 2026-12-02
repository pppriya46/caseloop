"""System health numbers for the reviewer UI's "System health" page.

Only totals are shared across reviewers (no applicant data). The list of
failed reviews is limited to the reviewer's own cases.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from caseloop.core.schemas import FailedReviewOut, ModelUsageOut, SystemStats
from caseloop.db.models import Case, CaseVersion, ReviewAttempt, ReviewJob


def _counts(session: Session, column) -> dict[str, int]:
    return {str(k): n for k, n in session.execute(
        select(column, func.count()).group_by(column)).all() if k is not None}


def system_stats(session: Session, reviewer_id: uuid.UUID, *, now: datetime | None = None) -> SystemStats:
    now = now or datetime.now(UTC)
    day_ago = now - timedelta(days=1)

    usage = []
    for model_id, reviews, calls, tin, tout, avg_s in session.execute(
        select(ReviewAttempt.model_id, func.count(), func.sum(ReviewAttempt.model_calls),
               func.sum(ReviewAttempt.input_tokens), func.sum(ReviewAttempt.output_tokens),
               func.avg(func.extract("epoch", ReviewAttempt.finished_at - ReviewAttempt.started_at)))
        .where(ReviewAttempt.model_id.is_not(None))
        .group_by(ReviewAttempt.model_id).order_by(func.count().desc())
    ).all():
        usage.append(ModelUsageOut(model_id=model_id, reviews=reviews, model_calls=calls or 0,
                                   input_tokens=tin or 0, output_tokens=tout or 0,
                                   avg_seconds=round(float(avg_s), 1) if avg_s is not None else None))

    last_24h = session.scalar(select(func.count()).select_from(ReviewAttempt)
                              .where(ReviewAttempt.started_at >= day_ago)) or 0
    failed_24h = session.scalar(select(func.count()).select_from(ReviewAttempt)
                                .where(ReviewAttempt.started_at >= day_ago,
                                       ReviewAttempt.status == "failed")) or 0

    failed = []
    for job, fields in session.execute(
        select(ReviewJob, CaseVersion.application_fields)
        .join(Case, Case.id == ReviewJob.case_id)
        .join(CaseVersion, (CaseVersion.case_id == Case.id) & (CaseVersion.version == ReviewJob.case_version))
        .where(ReviewJob.status == "dead", Case.owner_id == reviewer_id)
        .order_by(ReviewJob.finished_at.desc().nullslast()).limit(20)
    ).all():
        category = session.scalar(select(ReviewAttempt.error_category)
                                  .where(ReviewAttempt.job_id == job.id)
                                  .order_by(ReviewAttempt.attempt_no.desc()).limit(1))
        failed.append(FailedReviewOut(case_id=job.case_id, case_version=job.case_version,
                                      applicant=(fields or {}).get("full_name") or None,
                                      failed_attempts=job.failed_attempts, error_category=category,
                                      finished_at=job.finished_at))

    return SystemStats(
        jobs_by_status=_counts(session, ReviewJob.status),
        attempts_by_status=_counts(session, ReviewAttempt.status),
        failures_by_category=_counts(session, ReviewAttempt.error_category),
        reviews_last_24h=last_24h, failed_attempts_last_24h=failed_24h,
        model_usage=usage, my_failed_reviews=failed,
    )

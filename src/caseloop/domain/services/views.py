"""Read-only views for the API: a reviewer's cases, one case in detail, its timeline.

Reads take no locks. Every view checks ownership first.
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from caseloop.core.schemas import (
    CaseDetail,
    CaseSummary,
    CheckOut,
    DocumentOut,
    EventOut,
    EvidenceOut,
    IssueOut,
    JobOut,
    ReviewOut,
    TaskOut,
)
from caseloop.db.models import (
    ApprovedTask,
    Case,
    CaseEvent,
    CaseIssue,
    CaseVersion,
    DocumentVersion,
    Finding,
    IssueStatus,
    ProposalStatus,
    ReviewAttempt,
    ReviewJob,
    TaskProposal,
)
from caseloop.domain.checklist import checklist_from_db
from caseloop.domain.errors import Forbidden, NotFound


def owned_case(session: Session, case_id: uuid.UUID, reviewer_id: uuid.UUID) -> Case:
    case = session.get(Case, case_id)
    if case is None:
        raise NotFound(f"case {case_id} not found")
    if case.owner_id != reviewer_id:
        raise Forbidden("this case belongs to another reviewer")
    return case


def list_cases(session: Session, reviewer_id: uuid.UUID) -> list[CaseSummary]:
    open_issues = (select(CaseIssue.case_id, func.count().label("n"))
                   .where(CaseIssue.status == IssueStatus.OPEN)
                   .group_by(CaseIssue.case_id).subquery())
    last_event = (select(CaseEvent.case_id, func.max(CaseEvent.created_at).label("at"))
                  .group_by(CaseEvent.case_id).subquery())
    latest_job = aliased(ReviewJob)
    reviewed_job = aliased(ReviewJob)
    rows = session.execute(
        select(Case, CaseVersion.application_fields, reviewed_job.case_version,
               func.coalesce(open_issues.c.n, 0), latest_job.status,
               func.coalesce(last_event.c.at, Case.created_at))
        .join(CaseVersion, (CaseVersion.case_id == Case.id)
              & (CaseVersion.version == Case.current_version))
        .outerjoin(ReviewAttempt, ReviewAttempt.id == Case.current_review_id)
        .outerjoin(reviewed_job, reviewed_job.id == ReviewAttempt.job_id)
        .outerjoin(latest_job, (latest_job.case_id == Case.id)
                   & (latest_job.case_version == Case.current_version))
        .outerjoin(open_issues, open_issues.c.case_id == Case.id)
        .outerjoin(last_event, last_event.c.case_id == Case.id)
        .where(Case.owner_id == reviewer_id)
        .order_by(Case.created_at.desc())
    ).all()
    return [
        CaseSummary(id=c.id, applicant=(fields or {}).get("full_name") or None, status=c.status,
                    current_version=c.current_version, reviewed_version=reviewed,
                    open_issues=n, created_at=c.created_at, job_status=job_status,
                    updated_at=updated_at)
        for c, fields, reviewed, n, job_status, updated_at in rows
    ]


def owned_document(session: Session, document_id: uuid.UUID,
                   reviewer_id: uuid.UUID) -> DocumentVersion:
    """A document of one of the reviewer's cases (for the PDF viewer)."""
    doc = session.get(DocumentVersion, document_id)
    if doc is None:
        raise NotFound(f"document {document_id} not found")
    owned_case(session, doc.case_id, reviewer_id)
    return doc


def case_detail(session: Session, case_id: uuid.UUID, reviewer_id: uuid.UUID) -> CaseDetail:
    case = owned_case(session, case_id, reviewer_id)
    cv = session.get(CaseVersion, (case.id, case.current_version))
    checklist = checklist_from_db(session, cv.checklist_version)
    descriptions = {i.id: i.description for i in checklist.items}

    docs_by_id = {d.id: d for d in session.scalars(
        select(DocumentVersion).where(DocumentVersion.case_id == case.id))}
    documents = [
        DocumentOut(id=d.id, doc_type=d.doc_type, filename=d.filename,
                    extract_status=d.extract_status, page_count=len(d.pages),
                    uploaded_at=d.uploaded_at)
        for d in (docs_by_id[i] for i in cv.document_version_ids)
    ]

    job = session.scalars(select(ReviewJob).where(ReviewJob.case_id == case.id,
                                                  ReviewJob.case_version == case.current_version)).first()
    latest_job = None
    if job is not None:
        attempts = session.scalar(select(func.count()).where(ReviewAttempt.job_id == job.id))
        latest_job = JobOut(id=job.id, case_version=job.case_version, status=job.status,
                            attempts=attempts, failed_attempts=job.failed_attempts)

    review = None
    if case.current_review_id is not None:
        attempt = session.get(ReviewAttempt, case.current_review_id)
        review_job = session.get(ReviewJob, attempt.job_id)
        review = ReviewOut(
            review_id=attempt.id, case_version=review_job.case_version,
            attempt_no=attempt.attempt_no, model_id=attempt.model_id,
            finished_at=attempt.finished_at,
            checks=[CheckOut(checklist_item=item_id, description=descriptions.get(item_id, item_id),
                             result=c["result"], note=c.get("note"))
                    for item_id, c in attempt.check_results.items()],
        )

    def evidence(raw: list[dict]) -> list[EvidenceOut]:
        out = []
        for e in raw:
            d = docs_by_id.get(uuid.UUID(e["document_version_id"]))
            out.append(EvidenceOut(document_version_id=e["document_version_id"],
                                   filename=d.filename if d else "?",
                                   doc_type=d.doc_type if d else "?",
                                   page=e["page"], quote=e["quote"],
                                   ocr=bool(d) and any(p.get("ocr") for p in d.pages
                                                       if p["page"] == e["page"])))
        return out

    review_version = dict(session.execute(
        select(ReviewAttempt.id, ReviewJob.case_version)
        .join(ReviewJob, ReviewJob.id == ReviewAttempt.job_id)
        .where(ReviewJob.case_id == case.id)).all())

    issues = []
    for issue in session.scalars(select(CaseIssue).where(CaseIssue.case_id == case.id)
                                 .order_by(CaseIssue.created_at)):
        last = session.scalars(select(Finding).where(Finding.issue_id == issue.id)
                               .order_by(Finding.created_at.desc()).limit(1)).first()
        issues.append(IssueOut(
            id=issue.id, checklist_item=issue.checklist_item,
            description=descriptions.get(issue.checklist_item, issue.checklist_item),
            issue_type=issue.issue_type, field=issue.field, status=issue.status,
            found_in_current_review=issue.last_seen_review_id == case.current_review_id,
            last_seen_version=review_version.get(issue.last_seen_review_id),
            resolved_in_version=review_version.get(issue.resolved_review_id),
            summary=last.summary if last else None, uncertain=last.uncertain if last else False,
            evidence=evidence(last.evidence) if last else [],
        ))
    issue_items = {i.id: i.checklist_item for i in issues}

    tasks = []
    approved = dict(session.execute(
        select(ApprovedTask.proposal_id, ApprovedTask.id)
        .join(TaskProposal, TaskProposal.id == ApprovedTask.proposal_id)
        .where(TaskProposal.case_id == case.id)).all())
    for p in session.scalars(select(TaskProposal).where(
            TaskProposal.case_id == case.id, TaskProposal.status != ProposalStatus.WITHDRAWN)
            .order_by(TaskProposal.created_at)):
        tasks.append(TaskOut(
            id=p.id, issue_id=p.issue_id, checklist_item=issue_items.get(p.issue_id, "?"),
            text=p.text, status=p.status,
            approvable=(p.status == ProposalStatus.ACTIVE
                        and p.last_affirmed_review_id == case.current_review_id),
            approved_task_id=approved.get(p.id),
        ))

    return CaseDetail(
        id=case.id, status=case.status, current_version=case.current_version,
        checklist_version=cv.checklist_version, application_fields=cv.application_fields,
        documents=documents, latest_job=latest_job, review=review, issues=issues, tasks=tasks,
    )


def timeline(session: Session, case_id: uuid.UUID, reviewer_id: uuid.UUID) -> list[EventOut]:
    owned_case(session, case_id, reviewer_id)
    events = session.scalars(select(CaseEvent).where(CaseEvent.case_id == case_id)
                             .order_by(CaseEvent.id))
    return [EventOut.model_validate(e, from_attributes=True) for e in events]


def current_job_id(session: Session, case_id: uuid.UUID, reviewer_id: uuid.UUID) -> uuid.UUID:
    case = owned_case(session, case_id, reviewer_id)
    job_id = session.scalar(select(ReviewJob.id).where(
        ReviewJob.case_id == case.id, ReviewJob.case_version == case.current_version))
    if job_id is None:
        raise NotFound("no review job for the current version")
    return job_id

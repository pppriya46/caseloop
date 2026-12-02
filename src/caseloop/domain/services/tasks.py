"""Transactions E (approve) and F (reject) from DESIGN.md. Only humans call these, via the REST API.

Approve:
1. Lock the case and check that the reviewer owns it.
2. Already approved? Return the existing task (a double click is safe).
3. The proposal must be active AND affirmed by the case's current review;
   otherwise it is stale (409): the reviewer is looking at an older result.
4. Insert approved_tasks (unique on proposal_id is the last line of defence),
   mark the proposal approved, and write the event.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from caseloop.db.models import ApprovedTask, Case, EventType, ProposalStatus, TaskProposal
from caseloop.domain.errors import Forbidden, NotFound, Stale
from caseloop.domain.events import add_event


@dataclass(frozen=True)
class ApprovalResult:
    approved_task_id: uuid.UUID
    proposal_id: uuid.UUID
    created: bool  # False when it was already approved (idempotent repeat)


def _lock_for_proposal(session: Session, proposal_id: uuid.UUID, reviewer_id: uuid.UUID):
    case_id = session.scalar(select(TaskProposal.case_id).where(TaskProposal.id == proposal_id))
    if case_id is None:
        raise NotFound(f"task {proposal_id} not found")
    case = session.scalars(select(Case).where(Case.id == case_id).with_for_update()
                           .execution_options(populate_existing=True)).one()
    if case.owner_id != reviewer_id:
        raise Forbidden("only the case owner can decide on its tasks")
    proposal = session.get(TaskProposal, proposal_id, populate_existing=True)
    return case, proposal


def _existing_approval(session: Session, proposal_id: uuid.UUID) -> ApprovedTask | None:
    return session.scalars(select(ApprovedTask).where(ApprovedTask.proposal_id == proposal_id)).first()


def approve_task(session: Session, proposal_id: uuid.UUID, reviewer_id: uuid.UUID) -> ApprovalResult:
    try:
        case, proposal = _lock_for_proposal(session, proposal_id, reviewer_id)
        existing = _existing_approval(session, proposal_id)
        if existing is not None:
            session.commit()
            return ApprovalResult(existing.id, proposal_id, created=False)
        if proposal.status != ProposalStatus.ACTIVE:
            raise Stale(f"this task is {proposal.status} and cannot be approved")
        if proposal.last_affirmed_review_id != case.current_review_id:
            raise Stale("this task is from an older review; reload the case and decide again")

        task = ApprovedTask(id=uuid.uuid4(), proposal_id=proposal_id, approved_by=reviewer_id,
                            approved_review_id=case.current_review_id)
        session.add(task)
        proposal.status = ProposalStatus.APPROVED
        add_event(session, case.id, EventType.TASK_APPROVED, case_version=case.current_version,
                  review_id=case.current_review_id, issue_id=proposal.issue_id,
                  payload={"proposal_id": str(proposal_id), "approved_task_id": str(task.id),
                           "text": proposal.text})
        session.commit()
        return ApprovalResult(task.id, proposal_id, created=True)
    except IntegrityError:
        # Only reachable if something bypassed the case lock: the unique key still holds.
        session.rollback()
        existing = _existing_approval(session, proposal_id)
        if existing is None:
            raise
        session.commit()
        return ApprovalResult(existing.id, proposal_id, created=False)
    except BaseException:
        session.rollback()
        raise


def reject_task(session: Session, proposal_id: uuid.UUID, reviewer_id: uuid.UUID,
                reason: str | None = None) -> None:
    """The optional reason is kept in the task_rejected timeline event (audit trail)."""
    try:
        case, proposal = _lock_for_proposal(session, proposal_id, reviewer_id)
        if proposal.status == ProposalStatus.REJECTED:
            session.commit()  # repeat click: nothing to do
            return
        if proposal.status != ProposalStatus.ACTIVE:
            raise Stale(f"this task is {proposal.status} and cannot be rejected")
        proposal.status = ProposalStatus.REJECTED
        add_event(session, case.id, EventType.TASK_REJECTED, case_version=case.current_version,
                  review_id=case.current_review_id, issue_id=proposal.issue_id,
                  payload={"proposal_id": str(proposal_id), "text": proposal.text,
                           "reason": (reason or "").strip()[:500] or None})
        session.commit()
    except BaseException:
        session.rollback()
        raise

"""The facts behind a "Draft message" request: one approved task and its issue.

Read-only (no locks, nothing written). Long numbers are masked before anything
leaves for the model: the draft never needs a full ID or account number.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from caseloop.agent.drafting import masked
from caseloop.db.models import (
    Case,
    CaseIssue,
    CaseVersion,
    DocumentVersion,
    Finding,
    ProposalStatus,
    TaskProposal,
)
from caseloop.domain.checklist import checklist_from_db
from caseloop.domain.errors import Forbidden, InvalidInput, NotFound

DOC_NAMES = {"photo_id": "photo ID", "bank_statement": "bank statement",
             "utility_bill": "utility bill", "other": "other document"}


def message_facts(session: Session, proposal_id: uuid.UUID, reviewer_id: uuid.UUID) -> dict[str, Any]:
    proposal = session.get(TaskProposal, proposal_id)
    if proposal is None:
        raise NotFound(f"task {proposal_id} not found")
    case = session.get(Case, proposal.case_id)
    if case.owner_id != reviewer_id:
        raise Forbidden("only the case owner can draft messages for its tasks")
    if proposal.status != ProposalStatus.APPROVED:
        raise InvalidInput("approve the task before drafting a message to the applicant")

    issue = session.get(CaseIssue, proposal.issue_id)
    cv = session.get(CaseVersion, (case.id, case.current_version))
    checklist = checklist_from_db(session, cv.checklist_version)
    item = next((i for i in checklist.items if i.id == issue.checklist_item), None)
    finding = session.scalars(select(Finding).where(Finding.issue_id == issue.id)
                              .order_by(Finding.created_at.desc())).first()

    evidence = []
    for e in (finding.evidence if finding else []):
        doc = session.get(DocumentVersion, uuid.UUID(str(e["document_version_id"])))
        evidence.append({"document": DOC_NAMES.get(doc.doc_type, doc.doc_type) if doc else "document",
                         "page": e["page"], "text_on_document": e["quote"]})
    fields = cv.application_fields or {}
    return masked({
        "applicant_name": fields.get("full_name") or "",
        "check": item.description if item else issue.checklist_item,
        "form_field": issue.field,
        "form_value": fields.get(issue.field),
        "problem": finding.summary if finding else None,
        "evidence": evidence,
        "approved_task": proposal.text,
    })

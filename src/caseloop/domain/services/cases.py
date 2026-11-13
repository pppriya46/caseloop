"""Transactions A (create a case) and B (upload documents) from DESIGN.md.

Both follow the same shape:
1. Outside the transaction: validate, hash, extract and store the PDFs.
2. One transaction: insert the documents, the new frozen case version, the
   review job and its outbox row, and the timeline events. Either all of it is
   committed or none of it.

Upload (B) locks the case row, so it is serialized with publish (D) and approve
(E). That is what makes "the review was for an older version" detectable.

Each function owns its transaction: it commits on success and rolls back on error.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from caseloop.core.schemas import ReviewJobMessage
from caseloop.core.storage import Storage
from caseloop.db.models import (
    Case,
    CaseStatus,
    CaseVersion,
    DocumentVersion,
    EventType,
    JobStatus,
    OutboxEvent,
    ReviewJob,
)
from caseloop.domain.checklist import DEFAULT_VERSION, ChecklistDef, checklist_from_db
from caseloop.domain.documents.ingest import IncomingFile, PreparedDocument, prepare_documents
from caseloop.domain.documents.slots import apply_slots
from caseloop.domain.errors import Forbidden, InvalidInput, NotFound
from caseloop.domain.events import add_event

OUTBOX_REVIEW_JOB = "review_job"


@dataclass(frozen=True)
class Submitted:
    case_id: uuid.UUID
    version: int
    job_id: uuid.UUID
    document_ids: list[uuid.UUID]


def _clean_fields(checklist: ChecklistDef, fields: dict) -> dict[str, str]:
    known = {f.id for f in checklist.fields}
    unknown = sorted(set(fields) - known)
    if unknown:
        raise InvalidInput(f"unknown form fields {unknown}; allowed: {sorted(known)}")
    return {k: ("" if v is None else str(v).strip()) for k, v in fields.items()}


def _enqueue_review(session: Session, case_id: uuid.UUID, version: int) -> uuid.UUID:
    """The job row and its outbox row, in the caller's transaction."""
    job = ReviewJob(id=uuid.uuid4(), case_id=case_id, case_version=version, status=JobStatus.QUEUED)
    session.add(job)
    session.flush()
    message = ReviewJobMessage(job_id=job.id, case_id=case_id, case_version=version)
    session.add(OutboxEvent(event_type=OUTBOX_REVIEW_JOB, payload=message.model_dump(mode="json")))
    return job.id


def _insert_documents(session, case_id, reviewer_id, version, docs: list[PreparedDocument]) -> None:
    session.add_all(d.to_row(case_id, reviewer_id) for d in docs)
    session.flush()
    for d in docs:
        add_event(session, case_id, EventType.DOCUMENT_UPLOADED, case_version=version,
                  document_version_id=d.id,
                  payload={"doc_type": d.doc_type, "filename": d.filename,
                           "extract_status": str(d.extract_status)})


def create_case(
    session: Session,
    storage: Storage,
    *,
    owner_id: uuid.UUID,
    application_fields: dict,
    files: list[IncomingFile],
    checklist_version: str = DEFAULT_VERSION,
) -> Submitted:
    """Transaction A: a new case with its form fields and first PDFs, as version 1."""
    try:
        checklist = checklist_from_db(session, checklist_version)
    except LookupError:
        raise InvalidInput(f"unknown checklist {checklist_version!r}") from None
    fields = _clean_fields(checklist, application_fields)
    session.commit()  # end the read; nothing is held open while files are stored

    case_id = uuid.uuid4()
    docs = prepare_documents(storage, case_id, files, checklist.doc_types)  # A.1

    try:  # A.2
        session.add(Case(id=case_id, owner_id=owner_id, current_version=1, status=CaseStatus.OPEN))
        session.flush()
        add_event(session, case_id, EventType.CASE_CREATED, case_version=1,
                  payload={"checklist_version": checklist_version})
        _insert_documents(session, case_id, owner_id, 1, docs)
        session.add(CaseVersion(
            case_id=case_id, version=1, checklist_version=checklist_version,
            application_fields=fields,
            document_version_ids=apply_slots([], [(d.id, d.doc_type) for d in docs]),
        ))
        session.flush()
        job_id = _enqueue_review(session, case_id, 1)
        session.commit()
    except BaseException:
        session.rollback()
        raise
    return Submitted(case_id, 1, job_id, [d.id for d in docs])


def upload_documents(
    session: Session,
    storage: Storage,
    *,
    case_id: uuid.UUID,
    reviewer_id: uuid.UUID,
    files: list[IncomingFile],
) -> Submitted:
    """Transaction B: new PDFs for an existing case make the next version."""
    case = session.get(Case, case_id)
    if case is None:
        raise NotFound(f"case {case_id} not found")
    if case.owner_id != reviewer_id:
        raise Forbidden("only the case owner can upload documents")
    current = session.get(CaseVersion, (case_id, case.current_version))
    checklist = checklist_from_db(session, current.checklist_version)
    session.commit()  # end the read before storing files

    docs = prepare_documents(storage, case_id, files, checklist.doc_types)  # B.1

    try:  # B.2
        case = session.scalars(
            select(Case).where(Case.id == case_id).with_for_update().execution_options(
                populate_existing=True)
        ).one()
        if case.owner_id != reviewer_id:
            raise Forbidden("only the case owner can upload documents")
        prev = session.get(CaseVersion, (case_id, case.current_version), populate_existing=True)
        prev_types = dict(session.execute(
            select(DocumentVersion.id, DocumentVersion.doc_type)
            .where(DocumentVersion.id.in_(prev.document_version_ids))
        ).all())
        new_version = case.current_version + 1

        _insert_documents(session, case_id, reviewer_id, new_version, docs)
        session.add(CaseVersion(
            case_id=case_id, version=new_version, checklist_version=prev.checklist_version,
            application_fields=dict(prev.application_fields),
            document_version_ids=apply_slots(
                [(i, prev_types[i]) for i in prev.document_version_ids],
                [(d.id, d.doc_type) for d in docs],
            ),
        ))
        case.current_version = new_version
        session.flush()
        job_id = _enqueue_review(session, case_id, new_version)
        session.commit()
    except BaseException:
        session.rollback()
        raise
    return Submitted(case_id, new_version, job_id, [d.id for d in docs])

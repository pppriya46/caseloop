"""Load one frozen case version: its form fields, checklist and documents."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from caseloop.db.models import CaseVersion, DocumentVersion, ExtractStatus
from caseloop.domain.checklist import ChecklistDef, checklist_from_db
from caseloop.domain.errors import NotFound


@dataclass(frozen=True)
class SnapshotDocument:
    id: uuid.UUID
    doc_type: str
    filename: str
    extract_status: str
    page_count: int

    @property
    def readable(self) -> bool:
        return self.extract_status == ExtractStatus.OK


@dataclass(frozen=True)
class Snapshot:
    case_id: uuid.UUID
    version: int
    checklist: ChecklistDef
    application_fields: dict[str, Any]
    documents: list[SnapshotDocument]


def load_snapshot(session: Session, case_id: uuid.UUID, version: int) -> Snapshot:
    cv = session.get(CaseVersion, (case_id, version))
    if cv is None:
        raise NotFound(f"case {case_id} has no version {version}")
    rows = session.execute(
        select(
            DocumentVersion.id,
            DocumentVersion.doc_type,
            DocumentVersion.filename,
            DocumentVersion.extract_status,
            DocumentVersion.pages,
        ).where(DocumentVersion.id.in_(cv.document_version_ids))
    ).all()
    by_id = {
        r.id: SnapshotDocument(r.id, r.doc_type, r.filename, r.extract_status, len(r.pages))
        for r in rows
    }
    return Snapshot(
        case_id=case_id,
        version=version,
        checklist=checklist_from_db(session, cv.checklist_version),
        application_fields=dict(cv.application_fields),
        documents=[by_id[d] for d in cv.document_version_ids],  # snapshot order
    )

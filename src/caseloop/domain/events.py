"""The case timeline. Events are only ever added, in the same transaction as their action."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from caseloop.db.models import CaseEvent, EventType


def add_event(
    session: Session,
    case_id: uuid.UUID,
    event_type: EventType,
    *,
    case_version: int | None = None,
    review_id: uuid.UUID | None = None,
    document_version_id: uuid.UUID | None = None,
    issue_id: uuid.UUID | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    session.add(
        CaseEvent(
            case_id=case_id,
            event_type=event_type,
            case_version=case_version,
            review_id=review_id,
            document_version_id=document_version_id,
            issue_id=issue_id,
            payload=payload or {},
        )
    )

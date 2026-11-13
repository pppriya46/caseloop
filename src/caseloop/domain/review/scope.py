"""What one review attempt is allowed to see and change.

Every agent tool runs inside an AttemptScope. The worker gets a signed token for
its attempt and sends it to the MCP server in an HTTP header; the model never
sees it and never supplies a case, version or user id. Documents are named by
short refs (D1, D2, ...) in snapshot order, so the model cannot even name a
document outside this case version.

A scope only exists while the attempt is "running": once it is published,
outdated, superseded, abandoned or failed, every tool call is refused.
"""

from __future__ import annotations

import hashlib
import hmac
import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from caseloop.core import config
from caseloop.db.models import AttemptStatus, ReviewAttempt, ReviewJob
from caseloop.domain.checklist import ItemKind
from caseloop.domain.errors import DomainError, Forbidden
from caseloop.domain.review.snapshot import Snapshot, SnapshotDocument, load_snapshot


class ToolInputError(DomainError):
    """The model called a tool wrongly. The message is shown to the model so it can fix the call."""


def _sign(attempt_id: str) -> str:
    return hmac.new(config.ATTEMPT_TOKEN_SECRET.encode(), attempt_id.encode(),
                    hashlib.sha256).hexdigest()


def attempt_token(attempt_id: uuid.UUID) -> str:
    return f"{attempt_id}.{_sign(str(attempt_id))}"


def attempt_from_token(token: str | None) -> uuid.UUID:
    try:
        raw_id, sig = (token or "").split(".", 1)
        attempt_id = uuid.UUID(raw_id)
    except ValueError:
        raise Forbidden("missing or malformed attempt token") from None
    if not hmac.compare_digest(sig, _sign(str(attempt_id))):
        raise Forbidden("invalid attempt token")
    return attempt_id


@dataclass(frozen=True)
class AttemptScope:
    attempt: ReviewAttempt
    job: ReviewJob
    snapshot: Snapshot
    refs: dict[str, SnapshotDocument]  # "D1" -> document
    agent_items: list[str]  # model_check items the rules did not already decide

    @property
    def case_id(self) -> uuid.UUID:
        return self.snapshot.case_id

    def ref_of(self, document_id: uuid.UUID) -> str | None:
        return next((r for r, d in self.refs.items() if d.id == document_id), None)


def load_scope(session: Session, attempt_id: uuid.UUID, *, for_write: bool = False) -> AttemptScope:
    """Load the scope. With for_write, the attempt row is locked until the caller commits."""
    attempt = session.get(ReviewAttempt, attempt_id, with_for_update=for_write,
                          populate_existing=True)
    if attempt is None:
        raise Forbidden("unknown attempt")
    if attempt.status != AttemptStatus.RUNNING:
        raise ToolInputError(f"This review is {attempt.status} and can no longer use tools. Stop now.")
    job = session.get(ReviewJob, attempt.job_id)
    snap = load_snapshot(session, job.case_id, job.case_version)
    decided_by_rules = {k for k, v in attempt.check_results.items() if v.get("source") == "rule"}
    agent_items = [i.id for i in snap.checklist.items
                   if i.kind == ItemKind.MODEL_CHECK and i.id not in decided_by_rules]
    refs = {f"D{n}": d for n, d in enumerate(snap.documents, start=1)}
    return AttemptScope(attempt, job, snap, refs, agent_items)

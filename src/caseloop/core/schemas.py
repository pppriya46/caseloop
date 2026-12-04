"""Versioned Pydantic schemas shared across processes.

- The queue message (relay -> RabbitMQ -> worker) carries an explicit
  schema_version, so a worker can refuse a message format it does not know.
- Staged review output is what the agent's write tools save on a
  review_attempt (staged_findings, staged_proposals, check_results). Publish
  (DESIGN.md, transaction D) reads it back through these same models.
- API inputs for creating a case and uploading documents.

- API responses: what GET /cases/{id} and the other endpoints return.
"""

from __future__ import annotations

import uuid
from enum import StrEnum
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

QUEUE_SCHEMA_VERSION = 1
DEFAULT_SUBJECT = "applicant"

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,63}$")]


class _Schema(BaseModel):
    # Unknown keys are an error, not silently dropped: a typo in a tool call or
    # a message from a newer producer should fail loudly.
    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------
# Queue message
# --------------------------------------------------------------------------


class ReviewJobMessage(_Schema):
    """Body of the RabbitMQ message that asks a worker to review one case version."""

    schema_version: Literal[1] = QUEUE_SCHEMA_VERSION
    job_id: uuid.UUID
    case_id: uuid.UUID
    case_version: int = Field(ge=1)

    def to_bytes(self) -> bytes:
        return self.model_dump_json().encode()

    @classmethod
    def from_bytes(cls, body: bytes) -> ReviewJobMessage:
        return cls.model_validate_json(body)


# --------------------------------------------------------------------------
# Staged review output (saved on review_attempts, copied out at publish)
# --------------------------------------------------------------------------


class CheckResult(StrEnum):
    CLEAR = "clear"
    ISSUE = "issue"
    NOT_CHECKED = "not_checked"  # could not check (unreadable, budget): never resolves, needs a human
    NOT_APPLICABLE = "not_applicable"  # nothing to check (no document of the compared types)


class Evidence(_Schema):
    """One quote from one page of one document version. Pages are 1-based."""

    document_version_id: uuid.UUID
    page: int = Field(ge=1)
    quote: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class StagedFinding(_Schema):
    """A problem found by a deterministic check or by the agent's stage_finding tool.

    (checklist_item, issue_type, field, subject) is exactly what the issue key
    hashes, so two findings with the same four values are the same issue.
    """

    checklist_item: Identifier
    issue_type: Identifier
    field: Identifier
    subject: Identifier = DEFAULT_SUBJECT
    summary: ShortText
    uncertain: bool = False
    evidence: list[Evidence] = Field(default_factory=list, max_length=10)


class StagedProposal(_Schema):
    """A suggested next step for the reviewer, tied to the issue of one checklist item."""

    checklist_item: Identifier
    text: ShortText


class StagedCheck(_Schema):
    """The result of one checklist item in one attempt (record_check, or a deterministic rule)."""

    checklist_item: Identifier
    result: CheckResult
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None


# --------------------------------------------------------------------------
# API inputs
# --------------------------------------------------------------------------


class CaseCreate(_Schema):
    """Form fields sent with POST /cases. The PDFs come as multipart files next to it.

    Fields may be empty or missing: the deterministic checks report that as a
    missing_field issue, rather than the API refusing the case.
    """

    checklist_version: Identifier = "account_v1"
    application_fields: dict[Identifier, Annotated[str, StringConstraints(max_length=500)]]


class DocumentUpload(_Schema):
    """Metadata for one uploaded PDF. Allowed doc_type values come from the checklist."""

    doc_type: Identifier
    filename: Annotated[str, StringConstraints(min_length=1, max_length=255)]


# --------------------------------------------------------------------------
# API responses
# --------------------------------------------------------------------------


class _Out(BaseModel):
    model_config = ConfigDict(frozen=True)


class CaseCreated(_Out):
    case_id: uuid.UUID
    version: int
    job_id: uuid.UUID
    document_ids: list[uuid.UUID]


class DocumentOut(_Out):
    id: uuid.UUID
    doc_type: str
    filename: str
    extract_status: str
    page_count: int
    uploaded_at: datetime


class EvidenceOut(_Out):
    document_version_id: uuid.UUID
    filename: str
    doc_type: str
    page: int
    quote: str
    ocr: bool = False  # the page is a scan: the quote was read by OCR, so check the original


class CheckOut(_Out):
    checklist_item: str
    description: str
    result: str
    note: str | None = None


class IssueOut(_Out):
    id: uuid.UUID
    checklist_item: str
    description: str
    issue_type: str
    field: str
    status: str
    found_in_current_review: bool
    last_seen_version: int | None  # case version of the last review that found it
    resolved_in_version: int | None  # case version of the review that resolved it
    summary: str | None
    uncertain: bool
    evidence: list[EvidenceOut]


class TaskOut(_Out):
    id: uuid.UUID
    issue_id: uuid.UUID
    checklist_item: str
    text: str
    status: str
    approvable: bool  # active and affirmed by the current review
    approved_task_id: uuid.UUID | None = None


class ReviewOut(_Out):
    review_id: uuid.UUID
    case_version: int
    attempt_no: int
    model_id: str | None
    finished_at: datetime | None
    checks: list[CheckOut]


class JobOut(_Out):
    id: uuid.UUID
    case_version: int
    status: str
    attempts: int
    failed_attempts: int


class CaseSummary(_Out):
    id: uuid.UUID
    applicant: str | None
    status: str
    current_version: int
    reviewed_version: int | None
    open_issues: int
    created_at: datetime
    job_status: str | None = None  # review job of the current version: queued/running/published/...
    updated_at: datetime | None = None  # last timeline event (for "waiting longest")


class CaseDetail(_Out):
    id: uuid.UUID
    status: str
    current_version: int
    checklist_version: str
    application_fields: dict[str, Any]
    documents: list[DocumentOut]
    latest_job: JobOut | None
    review: ReviewOut | None  # the current published review (may be for an older version)
    issues: list[IssueOut]
    tasks: list[TaskOut]


class EventOut(_Out):
    id: int
    event_type: str
    case_version: int | None
    review_id: uuid.UUID | None
    document_version_id: uuid.UUID | None
    issue_id: uuid.UUID | None
    payload: dict[str, Any]
    created_at: datetime


class RejectIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class ReviewerOut(_Out):
    id: uuid.UUID
    name: str
    email: str | None = None


class LoginOut(_Out):
    token: str
    expires_at: int  # unix time
    reviewer: ReviewerOut


class ApprovalOut(_Out):
    approved_task_id: uuid.UUID
    proposal_id: uuid.UUID
    created: bool


class DraftOut(_Out):
    """A draft message to the applicant. Not stored and never sent by CaseLoop."""

    text: str
    model_id: str


class ModelUsageOut(_Out):
    model_id: str
    reviews: int
    model_calls: int
    input_tokens: int
    output_tokens: int
    avg_seconds: float | None


class FailedReviewOut(_Out):
    case_id: uuid.UUID
    case_version: int
    applicant: str | None
    failed_attempts: int
    error_category: str | None
    finished_at: datetime | None


class QueueOut(_Out):
    name: str
    messages: int | None  # None: could not ask RabbitMQ


class SystemStats(_Out):
    jobs_by_status: dict[str, int]
    attempts_by_status: dict[str, int]
    failures_by_category: dict[str, int]
    reviews_last_24h: int
    failed_attempts_last_24h: int
    model_usage: list[ModelUsageOut]
    my_failed_reviews: list[FailedReviewOut]
    queues: list[QueueOut] = []
    queue_error: str | None = None

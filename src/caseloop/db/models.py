"""CaseLoop database tables. See docs/design/DESIGN.md (v3) for the rules behind them.

Statuses are stored as text with CHECK constraints rather than Postgres enum
types, so adding a value later is a one-line migration.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Predictable constraint names, so migrations are readable and stable.
NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


# ---------------------------------------------------------------- statuses


class CaseStatus(StrEnum):
    OPEN = "open"
    NEEDS_HUMAN = "needs_human"


class ExtractStatus(StrEnum):
    OK = "ok"
    NO_TEXT = "no_text"
    FAILED = "failed"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    PUBLISHED = "published"
    OUTDATED = "outdated"
    DEAD = "dead"


JOB_FINAL = {JobStatus.PUBLISHED, JobStatus.OUTDATED, JobStatus.DEAD}


class AttemptStatus(StrEnum):
    RUNNING = "running"
    PUBLISHED = "published"
    OUTDATED = "outdated"
    SUPERSEDED = "superseded"  # another attempt of the same job published first
    ABANDONED = "abandoned"  # left running when the job finished (e.g. killed worker)
    FAILED = "failed"


class IssueStatus(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"


class ProposalStatus(StrEnum):
    ACTIVE = "active"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


class EventType(StrEnum):
    CASE_CREATED = "case_created"
    DOCUMENT_UPLOADED = "document_uploaded"
    REVIEW_PUBLISHED = "review_published"
    REVIEW_OUTDATED = "review_outdated"
    REVIEW_DEAD = "review_dead"
    ISSUE_OPENED = "issue_opened"
    ISSUE_RESOLVED = "issue_resolved"
    ISSUE_REOPENED = "issue_reopened"
    TASK_PROPOSED = "task_proposed"
    TASK_WITHDRAWN = "task_withdrawn"
    TASK_APPROVED = "task_approved"
    TASK_REJECTED = "task_rejected"
    CASE_NEEDS_HUMAN = "case_needs_human"


def _check_in(column: str, enum: type[StrEnum], name: str) -> CheckConstraint:
    values = ", ".join(f"'{v.value}'" for v in enum)
    return CheckConstraint(f"{column} IN ({values})", name=name)


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid4)


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


# ------------------------------------------------------------------ tables


class Reviewer(Base):
    __tablename__ = "reviewers"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    # Email + password sign-in (added Dec 1). Lower-cased email; scrypt hash only.
    email: Mapped[str | None] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str | None] = mapped_column(String(256))
    created_at: Mapped[datetime] = _created_at()


class Checklist(Base):
    """Never updated. A changed checklist must be stored under a new version."""

    __tablename__ = "checklists"

    version: Mapped[str] = mapped_column(String(50), primary_key=True)
    content: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = _created_at()


class Case(Base):
    """The row every upload, publish and approval locks (SELECT ... FOR UPDATE)."""

    __tablename__ = "cases"
    __table_args__ = (
        _check_in("status", CaseStatus, "status"),
        CheckConstraint("current_version >= 1", name="current_version_positive"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("reviewers.id"), nullable=False)
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # Points at the published review_attempts row. Circular with review_jobs,
    # so the FK is added after both tables exist (use_alter).
    current_review_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("review_attempts.id", use_alter=True), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=CaseStatus.OPEN)
    created_at: Mapped[datetime] = _created_at()


class DocumentVersion(Base):
    """Written once, complete (text extracted before insert), never updated."""

    __tablename__ = "document_versions"
    __table_args__ = (_check_in("extract_status", ExtractStatus, "extract_status"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), nullable=False, index=True)
    doc_type: Mapped[str] = mapped_column(String(50), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False, unique=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    # [{"page": 1, "text": "..."}, ...]
    pages: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    extract_status: Mapped[str] = mapped_column(String(20), nullable=False)
    uploaded_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("reviewers.id"), nullable=False)
    uploaded_at: Mapped[datetime] = _created_at()


class CaseVersion(Base):
    """A frozen snapshot of one submission. Never updated."""

    __tablename__ = "case_versions"
    __table_args__ = (CheckConstraint("version >= 1", name="version_positive"),)

    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    checklist_version: Mapped[str] = mapped_column(
        ForeignKey("checklists.version"), nullable=False
    )
    application_fields: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    document_version_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid), nullable=False, server_default=text("'{}'")
    )
    created_at: Mapped[datetime] = _created_at()


class ReviewJob(Base):
    """One job per case version. The unique key blocks duplicate jobs."""

    __tablename__ = "review_jobs"
    __table_args__ = (
        UniqueConstraint("case_id", "case_version"),
        ForeignKeyConstraint(
            ["case_id", "case_version"],
            ["case_versions.case_id", "case_versions.version"],
            name="fk_review_jobs_case_version",
        ),
        _check_in("status", JobStatus, "status"),
        Index("ix_review_jobs_status", "status"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    case_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    case_version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=JobStatus.QUEUED)
    # Set exactly once, inside the publish transaction.
    published_attempt_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("review_attempts.id", use_alter=True), nullable=True
    )
    failed_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = _created_at()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReviewAttempt(Base):
    """One try at a job. A published attempt is "a review" everywhere else."""

    __tablename__ = "review_attempts"
    __table_args__ = (
        UniqueConstraint("job_id", "attempt_no"),
        _check_in("status", AttemptStatus, "status"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("review_jobs.id"), nullable=False)
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    worker_id: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=AttemptStatus.RUNNING)

    # Staged output: invisible until the publish transaction copies it out.
    staged_findings: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    staged_proposals: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    # {checklist_item: {"result": "clear"|"issue"|"not_checked"|"not_applicable",
    #                   "note": ..., "source": "rule"|"agent"}}
    check_results: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )

    # Metrics for Phase 7.
    model_id: Mapped[str | None] = mapped_column(String(100))
    model_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tool_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejected_quotes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_category: Mapped[str | None] = mapped_column(String(50))
    started_at: Mapped[datetime] = _created_at()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CaseIssue(Base):
    """One row per issue per case, tracked across reviews by its stable key."""

    __tablename__ = "case_issues"
    __table_args__ = (
        UniqueConstraint("case_id", "issue_key"),
        _check_in("status", IssueStatus, "status"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), nullable=False)
    issue_key: Mapped[str] = mapped_column(String(64), nullable=False)
    checklist_item: Mapped[str] = mapped_column(String(100), nullable=False)
    issue_type: Mapped[str] = mapped_column(String(50), nullable=False)
    field: Mapped[str] = mapped_column(String(100), nullable=False)
    subject: Mapped[str] = mapped_column(String(50), nullable=False, default="applicant")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=IssueStatus.OPEN)
    first_seen_review_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("review_attempts.id"), nullable=False
    )
    last_seen_review_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("review_attempts.id"), nullable=False
    )
    resolved_review_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("review_attempts.id")
    )
    created_at: Mapped[datetime] = _created_at()


class Finding(Base):
    """What one published review saw for one issue. Never updated."""

    __tablename__ = "findings"
    __table_args__ = (UniqueConstraint("review_id", "issue_id"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    review_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("review_attempts.id"), nullable=False
    )
    issue_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("case_issues.id"), nullable=False, index=True
    )
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    uncertain: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # [{"document_version_id": "...", "page": 1, "quote": "..."}]
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = _created_at()


class TaskProposal(Base):
    """At most one live (non-withdrawn) proposal per issue."""

    __tablename__ = "task_proposals"
    __table_args__ = (
        _check_in("status", ProposalStatus, "status"),
        Index(
            "uq_task_proposals_live_per_issue",
            "issue_id",
            unique=True,
            postgresql_where=text("status <> 'withdrawn'"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), nullable=False)
    issue_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("case_issues.id"), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=ProposalStatus.ACTIVE)
    created_review_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("review_attempts.id"), nullable=False
    )
    # Approval is allowed only if this equals cases.current_review_id.
    last_affirmed_review_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("review_attempts.id"), nullable=False
    )
    created_at: Mapped[datetime] = _created_at()


class ApprovedTask(Base):
    """Only the human-facing approve endpoint writes here. One per proposal."""

    __tablename__ = "approved_tasks"

    id: Mapped[uuid.UUID] = _uuid_pk()
    proposal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("task_proposals.id"), nullable=False, unique=True
    )
    approved_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("reviewers.id"), nullable=False)
    approved_review_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("review_attempts.id"), nullable=False
    )
    approved_at: Mapped[datetime] = _created_at()


class CaseEvent(Base):
    """The timeline. Append-only; written in the same transaction as its action."""

    __tablename__ = "case_events"
    __table_args__ = (
        _check_in("event_type", EventType, "event_type"),
        Index("ix_case_events_case_order", "case_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id"), nullable=False)
    case_version: Mapped[int | None] = mapped_column(Integer)
    event_type: Mapped[str] = mapped_column(String(30), nullable=False)
    review_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("review_attempts.id"))
    document_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("document_versions.id")
    )
    issue_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("case_issues.id"))
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = _created_at()


class OutboxEvent(Base):
    """Written with the action; the relay publishes rows where published_at IS NULL."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        Index(
            "ix_outbox_events_unpublished",
            "id",
            postgresql_where=text("published_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = _created_at()
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

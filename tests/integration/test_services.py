"""Transactions A (create case) and B (upload): all-or-nothing, slot rule, ownership."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from caseloop.db.models import (
    Case,
    CaseEvent,
    CaseVersion,
    DocumentVersion,
    OutboxEvent,
    Reviewer,
    ReviewJob,
)
from caseloop.domain.errors import Forbidden, InvalidInput, NotFound
from caseloop.domain.services.cases import create_case, upload_documents

from .conftest import DEMO_FORM, demo_file


def _create(db, storage, reviewer):
    return create_case(db, storage, owner_id=reviewer.id, application_fields=DEMO_FORM, files=[
        demo_file("photo_id", "v1_photo_id.pdf"),
        demo_file("bank_statement", "v1_bank_statement.pdf"),
    ])


def _events(db, case_id):
    return db.scalars(select(CaseEvent.event_type).where(CaseEvent.case_id == case_id)
                      .order_by(CaseEvent.id)).all()


def _outbox_for(db, job_id):
    return db.scalars(select(OutboxEvent).where(
        OutboxEvent.payload["job_id"].astext == str(job_id))).all()


def test_create_case_writes_everything_in_one_go(seeded, storage, reviewer):
    db = seeded
    s = _create(db, storage, reviewer)

    case = db.get(Case, s.case_id)
    assert (case.current_version, case.status, case.owner_id) == (1, "open", reviewer.id)
    v1 = db.get(CaseVersion, (s.case_id, 1))
    assert v1.document_version_ids == s.document_ids
    assert v1.application_fields == DEMO_FORM

    docs = [db.get(DocumentVersion, i) for i in s.document_ids]
    assert [d.extract_status for d in docs] == ["ok", "ok"]
    assert all(storage.exists(d.storage_key) for d in docs)

    assert db.get(ReviewJob, s.job_id).status == "queued"
    [msg] = _outbox_for(db, s.job_id)
    assert msg.payload == {"schema_version": 1, "job_id": str(s.job_id),
                           "case_id": str(s.case_id), "case_version": 1}
    assert msg.published_at is None
    assert _events(db, s.case_id) == ["case_created", "document_uploaded", "document_uploaded"]


def test_unknown_form_field_creates_nothing(seeded, storage, reviewer):
    before = seeded.scalar(select(func.count()).select_from(Case))
    with pytest.raises(InvalidInput, match="unknown form fields"):
        create_case(seeded, storage, owner_id=reviewer.id,
                    application_fields=DEMO_FORM | {"favourite_colour": "blue"},
                    files=[demo_file("photo_id", "v1_photo_id.pdf")])
    assert seeded.scalar(select(func.count()).select_from(Case)) == before
    assert not storage.root.exists()  # validation happens before any file is stored


def test_upload_makes_next_version_and_replaces_slot(seeded, storage, reviewer):
    db = seeded
    s1 = _create(db, storage, reviewer)
    photo_id, old_statement = s1.document_ids

    s2 = upload_documents(db, storage, case_id=s1.case_id, reviewer_id=reviewer.id,
                          files=[demo_file("bank_statement", "v2_bank_statement_corrected.pdf")])
    assert s2.version == 2
    assert db.get(Case, s1.case_id).current_version == 2
    v2 = db.get(CaseVersion, (s1.case_id, 2))
    assert v2.document_version_ids == [photo_id, s2.document_ids[0]]  # statement replaced
    assert v2.application_fields == DEMO_FORM
    # history is kept: v1 still points at the old statement, and its row still exists
    assert db.get(CaseVersion, (s1.case_id, 1)).document_version_ids == [photo_id, old_statement]
    assert db.get(DocumentVersion, old_statement) is not None

    assert db.get(ReviewJob, s2.job_id).case_version == 2
    assert len(_outbox_for(db, s2.job_id)) == 1


def test_only_the_owner_can_upload(seeded, storage, reviewer):
    db = seeded
    s = _create(db, storage, reviewer)
    other = Reviewer(name="Someone else", token_hash=uuid.uuid4().hex)
    db.add(other)
    db.commit()
    with pytest.raises(Forbidden):
        upload_documents(db, storage, case_id=s.case_id, reviewer_id=other.id,
                         files=[demo_file("other", "v1_photo_id.pdf")])
    assert db.get(Case, s.case_id).current_version == 1


def test_upload_to_unknown_case(seeded, storage, reviewer):
    with pytest.raises(NotFound):
        upload_documents(seeded, storage, case_id=uuid.uuid4(), reviewer_id=reviewer.id,
                         files=[demo_file("other", "v1_photo_id.pdf")])

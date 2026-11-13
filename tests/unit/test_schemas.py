"""Shared schemas: the queue message round-trips and bad input is refused."""

from __future__ import annotations

import json
import uuid

import pytest
from pydantic import ValidationError

from caseloop.core.schemas import (
    CaseCreate,
    CheckResult,
    Evidence,
    ReviewJobMessage,
    StagedCheck,
    StagedFinding,
)


def _msg(**over):
    data = {"job_id": uuid.uuid4(), "case_id": uuid.uuid4(), "case_version": 2} | over
    return ReviewJobMessage(**data)


def test_queue_message_round_trip():
    msg = _msg()
    assert ReviewJobMessage.from_bytes(msg.to_bytes()) == msg
    assert json.loads(msg.to_bytes())["schema_version"] == 1


@pytest.mark.parametrize(
    "change",
    [
        {"schema_version": 2},  # unknown future format
        {"case_version": 0},  # versions start at 1
        {"extra": "x"},  # unknown key
    ],
)
def test_queue_message_rejects_bad_bodies(change):
    body = json.loads(_msg().to_bytes()) | change
    with pytest.raises(ValidationError):
        ReviewJobMessage.from_bytes(json.dumps(body).encode())


def test_finding_defaults_subject_and_validates_evidence():
    f = StagedFinding(
        checklist_item="address_match",
        issue_type="conflict",
        field="address",
        summary="Form says Boulder, bank statement says Denver.",
        evidence=[Evidence(document_version_id=uuid.uuid4(), page=1, quote="  Denver, CO 80202 ")],
    )
    assert f.subject == "applicant"
    assert f.evidence[0].quote == "Denver, CO 80202"

    with pytest.raises(ValidationError):
        Evidence(document_version_id=uuid.uuid4(), page=0, quote="x")  # pages are 1-based
    with pytest.raises(ValidationError):
        Evidence(document_version_id=uuid.uuid4(), page=1, quote="   ")  # empty quote


def test_identifiers_are_snake_case():
    with pytest.raises(ValidationError):
        StagedCheck(checklist_item="Address Match", result=CheckResult.CLEAR)
    with pytest.raises(ValidationError):
        StagedCheck(checklist_item="address_match", result="maybe")


def test_case_create_allows_empty_fields():
    # An empty field is a finding (missing_field), not an API error.
    c = CaseCreate(application_fields={"full_name": "Jane Doe", "id_number": ""})
    assert c.checklist_version == "account_v1"

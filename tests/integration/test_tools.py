"""The 8 agent tools: scoped to one attempt, staged writes, quote checking."""

from __future__ import annotations

import json
import uuid

import pytest

from caseloop.db.models import ReviewAttempt
from caseloop.domain.errors import Forbidden
from caseloop.domain.review import tools
from caseloop.domain.review.attempts import start_attempt
from caseloop.domain.review.publish import publish_attempt
from caseloop.domain.review.scope import ToolInputError, attempt_from_token, attempt_token
from caseloop.domain.services.cases import create_case, upload_documents

from .conftest import DEMO_FORM, demo_file, scanned_pdf

DENVER_LINE = "Mailing address: 2250 Blake St, Denver, CO 80205"


@pytest.fixture
def case_and_attempt(seeded, storage, reviewer):
    s = create_case(seeded, storage, owner_id=reviewer.id, application_fields=DEMO_FORM, files=[
        demo_file("photo_id", "v1_photo_id.pdf"),
        demo_file("bank_statement", "v1_bank_statement.pdf"),
    ])
    return s, start_attempt(seeded, s.job_id, "w1").attempt_id


def finding_args(**over):
    return {"checklist_item": "address_match", "summary": "Boulder vs Denver.",
            "evidence": [{"ref": "D2", "page": 1, "quote": DENVER_LINE}]} | over


# ---------------------------------------------------------------- read tools


def test_snapshot_uses_refs_and_never_exposes_ids(seeded, case_and_attempt):
    s, attempt_id = case_and_attempt
    snap = tools.get_case_snapshot(seeded, attempt_id)
    assert [(d["ref"], d["doc_type"]) for d in snap["documents"]] == [("D1", "photo_id"),
                                                                     ("D2", "bank_statement")]
    assert [i["checklist_item"] for i in snap["items_to_check"]] == [
        "name_match", "dob_match", "address_match", "id_number_match"]
    assert snap["already_decided"]["doc_photo_id"]["result"] == "clear"
    text = json.dumps(snap)
    for secret in [s.case_id, attempt_id, *s.document_ids]:
        assert str(secret) not in text


def test_read_document(seeded, case_and_attempt):
    _, attempt_id = case_and_attempt
    doc = tools.read_document(seeded, attempt_id, ref="D2", page=1)
    assert DENVER_LINE in doc["pages"][0]["text"]
    assert len(tools.read_document(seeded, attempt_id, ref="D2")["pages"]) == 2
    with pytest.raises(ToolInputError, match="Valid refs"):
        tools.read_document(seeded, attempt_id, ref="D9")
    with pytest.raises(ToolInputError, match="pages 1 to 2"):
        tools.read_document(seeded, attempt_id, ref="D2", page=3)


def test_unreadable_document_cannot_be_read(seeded, storage, reviewer, case_and_attempt):
    s, _ = case_and_attempt
    v2 = upload_documents(seeded, storage, case_id=s.case_id, reviewer_id=reviewer.id,
                          files=[scanned_pdf("other")])
    a2 = start_attempt(seeded, v2.job_id, "w1").attempt_id
    with pytest.raises(ToolInputError, match="no readable text"):
        tools.read_document(seeded, a2, ref="D3")


def test_previous_findings_after_a_published_review(seeded, case_and_attempt, storage, reviewer):
    s, a1 = case_and_attempt
    tools.stage_finding(seeded, a1, **finding_args())
    publish_attempt(seeded, a1)
    v2 = upload_documents(seeded, storage, case_id=s.case_id, reviewer_id=reviewer.id,
                          files=[demo_file("other", "v1_photo_id.pdf")])
    a2 = start_attempt(seeded, v2.job_id, "w1").attempt_id
    [issue] = tools.get_previous_findings(seeded, a2)["issues"]
    assert issue["checklist_item"] == "address_match" and issue["status"] == "open"
    assert issue["last_evidence"] == [{"ref": "D2", "page": 1, "quote": DENVER_LINE}]


# --------------------------------------------------------------- write tools


def test_stage_finding_with_a_real_quote(seeded, case_and_attempt):
    _, attempt_id = case_and_attempt
    out = tools.stage_finding(seeded, attempt_id, **finding_args(
        evidence=[{"ref": "D2", "page": 1, "quote": "2250 Blake St,\n  Denver"}]))  # whitespace differs
    assert out == {"staged": "finding", "checklist_item": "address_match", "evidence": 1}
    a = seeded.get(ReviewAttempt, attempt_id)
    assert a.staged_findings[-1]["field"] == "address"  # issue_type/field come from the checklist
    assert a.check_results["address_match"]["result"] == "issue"


def test_invented_quote_is_rejected_and_counted(seeded, case_and_attempt):
    _, attempt_id = case_and_attempt
    with pytest.raises(ToolInputError, match="not on D2 page 1"):
        tools.stage_finding(seeded, attempt_id, **finding_args(
            evidence=[{"ref": "D2", "page": 1, "quote": "Mailing address: 99 Fake Rd, Denver"}]))
    a = seeded.get(ReviewAttempt, attempt_id)
    seeded.refresh(a)
    assert a.rejected_quotes == 1
    assert not any(f["checklist_item"] == "address_match" for f in a.staged_findings)


@pytest.mark.parametrize("args, message", [
    (finding_args(checklist_item="doc_photo_id"), "not one of the items"),  # decided by rules
    (finding_args(evidence=[{"ref": "D1", "page": 1, "quote": "Name: MAYA R ORTIZ"}]),
     "compares against"),  # a photo ID is not proof of address
    (finding_args(evidence=[]), "at least one"),
    (finding_args(summary="   "), "Invalid finding"),
])
def test_stage_finding_refuses_bad_calls(seeded, case_and_attempt, args, message):
    _, attempt_id = case_and_attempt
    with pytest.raises(ToolInputError, match=message):
        tools.stage_finding(seeded, attempt_id, **args)


def test_record_check_rules(seeded, case_and_attempt):
    _, attempt_id = case_and_attempt
    with pytest.raises(ToolInputError, match="use stage_finding"):
        tools.record_check(seeded, attempt_id, "address_match", "issue")
    tools.stage_finding(seeded, attempt_id, **finding_args())
    with pytest.raises(ToolInputError, match="not clear"):
        tools.record_check(seeded, attempt_id, "address_match", "clear")
    assert tools.record_check(seeded, attempt_id, "dob_match", "clear")["result"] == "clear"


def test_propose_task_needs_a_finding_and_replaces(seeded, case_and_attempt):
    _, attempt_id = case_and_attempt
    with pytest.raises(ToolInputError, match="Stage a finding"):
        tools.propose_task(seeded, attempt_id, "address_match", "Ask about it.")
    tools.stage_finding(seeded, attempt_id, **finding_args())
    tools.propose_task(seeded, attempt_id, "address_match", "First wording.")
    tools.propose_task(seeded, attempt_id, "address_match", "Better wording.")
    assert seeded.get(ReviewAttempt, attempt_id).staged_proposals == [
        {"checklist_item": "address_match", "text": "Better wording."}]


def test_tools_stop_working_once_the_attempt_is_finished(seeded, case_and_attempt):
    _, attempt_id = case_and_attempt
    publish_attempt(seeded, attempt_id)
    with pytest.raises(ToolInputError, match="published"):
        tools.get_case_snapshot(seeded, attempt_id)
    with pytest.raises(ToolInputError, match="published"):
        tools.record_check(seeded, attempt_id, "dob_match", "clear")


# -------------------------------------------------------------------- tokens


def test_attempt_tokens():
    a = uuid.uuid4()
    assert attempt_from_token(attempt_token(a)) == a
    token = attempt_token(a)
    forged = f"{uuid.uuid4()}.{token.split('.')[1]}"  # someone else's id, a's signature
    tampered = token[:-1] + ("1" if token[-1] == "0" else "0")  # always a different last char
    for bad in [None, "", "nonsense", forged, tampered]:
        with pytest.raises(Forbidden):
            attempt_from_token(bad)

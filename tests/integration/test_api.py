"""The REST API end to end, with the demo case: auth, uploads, approve/reject, timeline.

Reviews run the way a worker runs them (review_job with the fake model), since
the API itself no longer has a way to start one."""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from caseloop.agent.fake import FakeModel
from caseloop.apps.api.main import create_app
from caseloop.apps.worker.review import direct_tools, review_job
from caseloop.domain.services.reviewers import create_reviewer

from .conftest import DEMO, DEMO_FORM, scanned_pdf


@pytest.fixture
def client(seeded, storage):
    app = create_app(session_scope=lambda: contextlib.nullcontext(seeded), storage=storage,
                     seed_on_startup=False)
    with TestClient(app) as c:
        yield c


@pytest.fixture
def review(seeded, client, auth):
    """Do what a worker does with the case's latest job (fake model, in-process tools)."""
    scope = lambda: contextlib.nullcontext(seeded)  # noqa: E731

    def run(case_id):
        job_id = client.get(f"/cases/{case_id}", headers=auth).json()["latest_job"]["id"]
        return asyncio.run(review_job(uuid.UUID(job_id), session_scope=scope, model=FakeModel(),
                                      tool_caller_for=direct_tools(scope)))
    return run


@pytest.fixture
def auth(seeded):
    _, token = create_reviewer(seeded, "Priya")
    return {"Authorization": f"Bearer {token}"}


def pdf(name):
    return (DEMO / "docs" / name).read_bytes()


def create_demo_case(client, auth):
    r = client.post("/cases", headers=auth, data={
        "application_fields": json.dumps(DEMO_FORM),
        "doc_types": ["photo_id", "bank_statement"],
    }, files=[
        ("files", ("id.pdf", pdf("v1_photo_id.pdf"), "application/pdf")),
        ("files", ("statement.pdf", pdf("v1_bank_statement.pdf"), "application/pdf")),
    ])
    assert r.status_code == 201, r.text
    return r.json()["case_id"]


def upload(client, auth, case_id, name, doc_type="bank_statement"):
    r = client.post(f"/cases/{case_id}/documents", headers=auth, data={"doc_types": [doc_type]},
                    files=[("files", (name, pdf(name), "application/pdf"))])
    assert r.status_code == 201, r.text
    return r.json()


def test_demo_over_the_api(client, auth, review):
    case_id = create_demo_case(client, auth)

    before = client.get(f"/cases/{case_id}", headers=auth).json()
    assert before["review"] is None and before["latest_job"]["status"] == "queued"

    r = review(case_id).publish
    assert r.outcome == "published" and r.opened == ["address_match"]

    case = client.get(f"/cases/{case_id}", headers=auth).json()
    [issue] = case["issues"]
    assert issue["status"] == "open" and issue["evidence"][0]["filename"] == "statement.pdf"
    assert issue["evidence"][0]["page"] == 1 and "Denver" in issue["evidence"][0]["quote"]
    [task] = case["tasks"]
    assert task["approvable"]
    checks = {c["checklist_item"]: c["result"] for c in case["review"]["checks"]}
    assert checks["address_match"] == "issue" and checks["dob_match"] == "clear"

    # Approve twice (double click): one approved task.
    first = client.post(f"/tasks/{task['id']}/approve", headers=auth).json()
    second = client.post(f"/tasks/{task['id']}/approve", headers=auth).json()
    assert first["created"] and not second["created"]
    assert first["approved_task_id"] == second["approved_task_id"]

    # The corrected statement resolves the issue.
    upload(client, auth, case_id, "v2_bank_statement_corrected.pdf")
    stale = client.get(f"/cases/{case_id}", headers=auth).json()
    assert stale["current_version"] == 2 and stale["review"]["case_version"] == 1  # UI can say so
    assert review(case_id).publish.resolved == ["address_match"]
    case = client.get(f"/cases/{case_id}", headers=auth).json()
    assert case["issues"][0]["status"] == "resolved"
    assert (case["issues"][0]["last_seen_version"], case["issues"][0]["resolved_in_version"]) == (1, 2)
    assert "D2" not in case["issues"][0]["summary"]  # internal refs never reach the reviewer
    assert case["tasks"][0]["status"] == "approved"  # a human decision is kept

    assert review(case_id).skipped  # a redelivered message changes nothing

    types = [e["event_type"] for e in client.get(f"/cases/{case_id}/timeline", headers=auth).json()]
    assert types == [
        "case_created", "document_uploaded", "document_uploaded",
        "issue_opened", "task_proposed", "review_published", "task_approved",
        "document_uploaded", "issue_resolved", "review_published",
    ]
    [summary] = client.get("/cases", headers=auth).json()
    assert summary["applicant"] == "Maya Rose Ortiz" and summary["open_issues"] == 0
    assert summary["job_status"] == "published" and summary["updated_at"] >= summary["created_at"]


def test_stale_task_cannot_be_approved(client, auth, review):
    case_id = create_demo_case(client, auth)
    review(case_id)
    task_id = client.get(f"/cases/{case_id}", headers=auth).json()["tasks"][0]["id"]

    # The new statement is a scan: the newest review cannot confirm the address issue,
    # so the task is no longer backed by the current review.
    scan = scanned_pdf("bank_statement")
    client.post(f"/cases/{case_id}/documents", headers=auth, data={"doc_types": ["bank_statement"]},
                files=[("files", ("scan.pdf", scan.data, "application/pdf"))])
    review(case_id)
    case = client.get(f"/cases/{case_id}", headers=auth).json()
    assert case["status"] == "needs_human" and case["issues"][0]["status"] == "open"
    assert not case["tasks"][0]["approvable"]

    r = client.post(f"/tasks/{task_id}/approve", headers=auth)
    assert r.status_code == 409 and "older review" in r.json()["detail"]


def test_withdrawn_task_cannot_be_approved(client, auth, review):
    case_id = create_demo_case(client, auth)
    review(case_id)
    task_id = client.get(f"/cases/{case_id}", headers=auth).json()["tasks"][0]["id"]
    upload(client, auth, case_id, "v2_bank_statement_corrected.pdf")
    review(case_id)  # resolves the issue
    r = client.post(f"/tasks/{task_id}/approve", headers=auth)
    assert r.status_code == 409 and "withdrawn" in r.json()["detail"]


def test_reject_is_idempotent_and_blocks_approval(client, auth, review):
    case_id = create_demo_case(client, auth)
    review(case_id)
    task_id = client.get(f"/cases/{case_id}", headers=auth).json()["tasks"][0]["id"]
    assert client.post(f"/tasks/{task_id}/reject", headers=auth).status_code == 204
    assert client.post(f"/tasks/{task_id}/reject", headers=auth).status_code == 204
    assert client.post(f"/tasks/{task_id}/approve", headers=auth).status_code == 409


def test_auth_and_ownership(client, auth, seeded):
    assert client.get("/cases").status_code == 401
    assert client.get("/cases", headers={"Authorization": "Bearer wrong"}).status_code == 401
    case_id = create_demo_case(client, auth)

    _, other = create_reviewer(seeded, "Someone else")
    other_auth = {"Authorization": f"Bearer {other}"}
    assert client.get(f"/cases/{case_id}", headers=other_auth).status_code == 403
    assert client.post(f"/cases/{case_id}/review-now", headers=auth).status_code == 404  # gone
    assert client.get("/cases", headers=other_auth).json() == []
    assert client.get(f"/cases/{uuid.uuid4()}", headers=auth).status_code == 404


def test_bad_uploads_are_422(client, auth):
    r = client.post("/cases", headers=auth, data={
        "application_fields": json.dumps(DEMO_FORM), "doc_types": ["photo_id"]},
        files=[("files", ("a.txt", b"not a pdf", "text/plain"))])
    assert r.status_code == 422 and "not a PDF" in r.json()["detail"]
    r = client.post("/cases", headers=auth, data={
        "application_fields": "[1, 2]", "doc_types": ["photo_id"]},
        files=[("files", ("id.pdf", pdf("v1_photo_id.pdf"), "application/pdf"))])
    assert r.status_code == 422
    r = client.post("/cases", headers=auth, data={
        "application_fields": json.dumps(DEMO_FORM), "doc_types": ["photo_id", "other"]},
        files=[("files", ("id.pdf", pdf("v1_photo_id.pdf"), "application/pdf"))])
    assert r.status_code == 422 and "one doc_type for each file" in r.json()["detail"]


def test_document_pdf_download(client, auth, seeded):
    case_id = create_demo_case(client, auth)
    doc = client.get(f"/cases/{case_id}", headers=auth).json()["documents"][0]
    r = client.get(f"/documents/{doc['id']}/file", headers=auth)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.content.startswith(b"%PDF") and "inline" in r.headers["content-disposition"]

    _, other = create_reviewer(seeded, "Someone else")
    assert client.get(f"/documents/{doc['id']}/file",
                      headers={"Authorization": f"Bearer {other}"}).status_code == 403
    assert client.get(f"/documents/{uuid.uuid4()}/file", headers=auth).status_code == 404
    assert client.get(f"/documents/{doc['id']}/file").status_code == 401


def test_reject_reason_is_kept_in_the_timeline(client, auth, review):
    case_id = create_demo_case(client, auth)
    review(case_id)
    task_id = client.get(f"/cases/{case_id}", headers=auth).json()["tasks"][0]["id"]
    r = client.post(f"/tasks/{task_id}/reject", headers=auth, json={"reason": "  AI was wrong  "})
    assert r.status_code == 204
    [event] = [e for e in client.get(f"/cases/{case_id}/timeline", headers=auth).json()
               if e["event_type"] == "task_rejected"]
    assert event["payload"]["reason"] == "AI was wrong"


def test_system_stats(client, auth, review):
    case_id = create_demo_case(client, auth)
    review(case_id)
    r = client.get("/system/stats", headers=auth)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["jobs_by_status"].get("published", 0) >= 1
    assert body["model_usage"][0]["model_id"] == "fake-rules-v1" and body["model_usage"][0]["reviews"] >= 1
    assert body["my_failed_reviews"] == []
    assert isinstance(body["queues"], list)  # queue depths, or a message if RabbitMQ is down
    assert client.get("/system/stats").status_code == 401


# ------------------------------------------------- draft message to the applicant


def test_draft_message_only_for_an_approved_task(client, auth, review, seeded):
    case_id = create_demo_case(client, auth)
    review(case_id)
    task_id = client.get(f"/cases/{case_id}", headers=auth).json()["tasks"][0]["id"]

    r = client.post(f"/tasks/{task_id}/draft-message", headers=auth)
    assert r.status_code == 422 and "approve" in r.json()["detail"]

    assert client.post(f"/tasks/{task_id}/approve", headers=auth).status_code == 200
    r = client.post(f"/tasks/{task_id}/draft-message", headers=auth)
    assert r.status_code == 200, r.text
    draft = r.json()
    assert draft["model_id"] == "fake-template-v1"  # tests never call Gemini
    assert draft["text"].startswith("Hello Maya,") and "Denver" in draft["text"]

    _, other = create_reviewer(seeded, "Someone else")
    r = client.post(f"/tasks/{task_id}/draft-message", headers={"Authorization": f"Bearer {other}"})
    assert r.status_code == 403
    assert client.post(f"/tasks/{uuid.uuid4()}/draft-message", headers=auth).status_code == 404
    # nothing was stored: the timeline has no new event for the draft
    events = [e["event_type"] for e in client.get(f"/cases/{case_id}/timeline", headers=auth).json()]
    assert events[-1] == "task_approved"


def test_draft_message_model_failure_is_a_clean_502(seeded, storage, auth, review):
    from caseloop.agent.model import ModelError

    class Down:
        model_id = "down"

        async def draft(self, facts):
            assert "123456789" not in str(facts)  # the ID number never leaves unmasked
            raise ModelError("Gemini error 503")

    app = create_app(session_scope=lambda: contextlib.nullcontext(seeded), storage=storage,
                     seed_on_startup=False, drafter=Down())
    with TestClient(app) as c:
        case_id = create_demo_case(c, auth)
        review(case_id)
        task_id = c.get(f"/cases/{case_id}", headers=auth).json()["tasks"][0]["id"]
        c.post(f"/tasks/{task_id}/approve", headers=auth)
        r = c.post(f"/tasks/{task_id}/draft-message", headers=auth)
    assert r.status_code == 502 and "try again" in r.json()["detail"].lower()

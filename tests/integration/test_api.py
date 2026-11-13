"""The REST API end to end, with the demo case: auth, uploads, review-now, approve/reject, timeline."""

from __future__ import annotations

import contextlib
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from caseloop.apps.api.main import create_app
from caseloop.domain.services.reviewers import create_reviewer

from .conftest import DEMO, DEMO_FORM, scanned_pdf


@pytest.fixture
def client(seeded, storage):
    app = create_app(session_scope=lambda: contextlib.nullcontext(seeded), storage=storage,
                     seed_on_startup=False, review_now_enabled=True)
    with TestClient(app) as c:
        yield c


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


def test_demo_over_the_api(client, auth):
    case_id = create_demo_case(client, auth)

    before = client.get(f"/cases/{case_id}", headers=auth).json()
    assert before["review"] is None and before["latest_job"]["status"] == "queued"

    r = client.post(f"/cases/{case_id}/review-now", headers=auth).json()
    assert r["outcome"] == "published" and r["opened"] == ["address_match"]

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
    r = client.post(f"/cases/{case_id}/review-now", headers=auth).json()
    assert r["resolved"] == ["address_match"]
    case = client.get(f"/cases/{case_id}", headers=auth).json()
    assert case["issues"][0]["status"] == "resolved"
    assert (case["issues"][0]["last_seen_version"], case["issues"][0]["resolved_in_version"]) == (1, 2)
    assert "D2" not in case["issues"][0]["summary"]  # internal refs never reach the reviewer
    assert case["tasks"][0]["status"] == "approved"  # a human decision is kept

    assert client.post(f"/cases/{case_id}/review-now", headers=auth).json()["skipped"]

    types = [e["event_type"] for e in client.get(f"/cases/{case_id}/timeline", headers=auth).json()]
    assert types == [
        "case_created", "document_uploaded", "document_uploaded",
        "issue_opened", "task_proposed", "review_published", "task_approved",
        "document_uploaded", "issue_resolved", "review_published",
    ]
    [summary] = client.get("/cases", headers=auth).json()
    assert summary["applicant"] == "Maya Rose Ortiz" and summary["open_issues"] == 0


def test_stale_task_cannot_be_approved(client, auth):
    case_id = create_demo_case(client, auth)
    client.post(f"/cases/{case_id}/review-now", headers=auth)
    task_id = client.get(f"/cases/{case_id}", headers=auth).json()["tasks"][0]["id"]

    # The new statement is a scan: the newest review cannot confirm the address issue,
    # so the task is no longer backed by the current review.
    scan = scanned_pdf("bank_statement")
    client.post(f"/cases/{case_id}/documents", headers=auth, data={"doc_types": ["bank_statement"]},
                files=[("files", ("scan.pdf", scan.data, "application/pdf"))])
    client.post(f"/cases/{case_id}/review-now", headers=auth)
    case = client.get(f"/cases/{case_id}", headers=auth).json()
    assert case["status"] == "needs_human" and case["issues"][0]["status"] == "open"
    assert not case["tasks"][0]["approvable"]

    r = client.post(f"/tasks/{task_id}/approve", headers=auth)
    assert r.status_code == 409 and "older review" in r.json()["detail"]


def test_withdrawn_task_cannot_be_approved(client, auth):
    case_id = create_demo_case(client, auth)
    client.post(f"/cases/{case_id}/review-now", headers=auth)
    task_id = client.get(f"/cases/{case_id}", headers=auth).json()["tasks"][0]["id"]
    upload(client, auth, case_id, "v2_bank_statement_corrected.pdf")
    client.post(f"/cases/{case_id}/review-now", headers=auth)  # resolves the issue
    r = client.post(f"/tasks/{task_id}/approve", headers=auth)
    assert r.status_code == 409 and "withdrawn" in r.json()["detail"]


def test_reject_is_idempotent_and_blocks_approval(client, auth):
    case_id = create_demo_case(client, auth)
    client.post(f"/cases/{case_id}/review-now", headers=auth)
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
    assert client.post(f"/cases/{case_id}/review-now", headers=other_auth).status_code == 403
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

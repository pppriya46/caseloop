"""Smoke test: the Streamlit app renders without errors when nobody is signed in."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest


@pytest.fixture(autouse=True)
def _no_auto_refresh(monkeypatch):
    """The sample case has a queued review; the page would keep refreshing itself."""
    monkeypatch.setenv("CASELOOP_UI_REFRESH_S", "0")

APP = Path(__file__).resolve().parents[2] / "src" / "caseloop" / "apps" / "ui" / "app.py"


def test_ui_renders_sign_in_prompt(monkeypatch):
    monkeypatch.delenv("CASELOOP_TOKEN", raising=False)
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not at.exception
    assert any("Sign in" in m.value for m in at.markdown)


def test_ui_does_not_import_caseloop():
    # The UI must use only the REST API (LAYOUT.md dependency rules).
    assert "import caseloop" not in APP.read_text() and "from caseloop" not in APP.read_text()


# ---- signed in, against a fake API -------------------------------------------

CASE_ID = "11111111-1111-1111-1111-111111111111"
CASE = {
    "id": CASE_ID, "status": "open", "current_version": 2, "checklist_version": "account_v1",
    "application_fields": {"full_name": "Maya Rose Ortiz", "address": "1420 Pearl Street"},
    "documents": [{"id": "d1", "doc_type": "bank_statement", "filename": "s.pdf",
                   "extract_status": "ok", "page_count": 2, "uploaded_at": "2026-11-13T10:00:00"}],
    "latest_job": {"id": "j", "case_version": 2, "status": "queued", "attempts": 0,
                   "failed_attempts": 0},
    "review": {"review_id": "r", "case_version": 1, "attempt_no": 1, "model_id": "fake",
               "finished_at": None, "checks": [
                   {"checklist_item": "address_match", "description": "Address matches.",
                    "result": "issue", "note": None}]},
    "issues": [{"id": "i1", "checklist_item": "address_match", "description": "Address matches.",
                "issue_type": "conflict", "field": "address", "status": "open",
                "found_in_current_review": True, "last_seen_version": 1,
                "resolved_in_version": None, "summary": "Boulder vs Denver", "uncertain": False,
                "evidence": [{"document_version_id": "d1", "filename": "s.pdf",
                              "doc_type": "bank_statement", "page": 1, "quote": "Denver"}]}],
    "tasks": [{"id": "t1", "issue_id": "i1", "checklist_item": "address_match",
               "text": "Ask about the address.", "status": "active", "approvable": True,
               "approved_task_id": None}],
}
EVENTS = [{"id": 1, "event_type": "issue_opened", "case_version": 1, "review_id": None,
           "document_version_id": None, "issue_id": "i1", "created_at": "2026-11-13T10:00:00",
           "payload": {"checklist_item": "address_match", "summary": "Boulder vs Denver"}}]


class _Resp:
    def __init__(self, data):
        import json as _json
        self.status_code, self._data = 200, data
        self.content = _json.dumps(data).encode()

    def json(self):
        return self._data


def _fake_api(method, url, **kwargs):
    path = url.split("8000", 1)[1]
    return _Resp({
        "/me": {"id": "r1", "name": "Tester"},
        "/cases": [{"id": CASE_ID, "applicant": "Maya Rose Ortiz", "status": "open",
                    "current_version": 2, "reviewed_version": 1, "open_issues": 1,
                    "created_at": "2026-11-13T10:00:00"}],
        f"/cases/{CASE_ID}": CASE,
        f"/cases/{CASE_ID}/timeline": EVENTS,
        "/checklists/account_v1": {"fields": [{"id": "full_name", "label": "Full legal name"}],
                                   "doc_types": ["photo_id", "other"]},
    }[path])


def _signed_in(monkeypatch, page):
    import httpx
    monkeypatch.setattr(httpx, "request", _fake_api)
    monkeypatch.setenv("CASELOOP_API_URL", "http://localhost:8000")
    at = AppTest.from_file(str(APP), default_timeout=30)
    at.session_state["token"] = "t"
    at.session_state["page"] = page
    return at


def test_switching_page_after_an_action_does_not_crash(monkeypatch):
    # Regression: creating a case used to set the menu's value after it was drawn.
    at = _signed_in(monkeypatch, "New case")
    at.run()
    assert not at.exception
    at.session_state["goto"] = "Cases"
    at.run()
    assert not at.exception
    assert at.sidebar.radio[0].value == "Cases"


def test_case_page_renders_issue_task_and_stale_banner(monkeypatch):
    at = _signed_in(monkeypatch, "Cases").run()
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "**Address: conflict**" in text and "Ask about the address." in text
    assert any("review shown is for version 1" in w.value for w in at.warning)
    assert [b.label for b in at.button if b.label in ("Approve", "Reject")] == ["Approve", "Reject"]


def test_resolved_issue_says_when_and_why(monkeypatch):
    resolved = dict(CASE["issues"][0], status="resolved", found_in_current_review=False,
                    resolved_in_version=2)
    task = dict(CASE["tasks"][0], status="approved", approvable=False)
    monkeypatch.setitem(CASE, "issues", [resolved])
    monkeypatch.setitem(CASE, "tasks", [task])
    at = _signed_in(monkeypatch, "Cases").run()
    assert not at.exception
    assert any("Resolved by the review of version 2" in s.value for s in at.success)
    assert any("found in version 1" in m.value for m in at.markdown)
    assert not [b for b in at.button if b.label in ("Approve", "Reject")]

"""Issue keys, quote matching and the deterministic checks."""

from __future__ import annotations

import uuid

import pytest

from caseloop.core.schemas import CheckResult
from caseloop.domain.checklist import load_checklist
from caseloop.domain.review.issues import issue_key, quote_on_page
from caseloop.domain.review.rules import run_rules
from caseloop.domain.review.snapshot import SnapshotDocument

CHECKLIST = load_checklist().definition
FULL_FORM = {"full_name": "Maya Rose Ortiz", "date_of_birth": "1990-03-07",
             "address": "1420 Pearl Street, Boulder, CO 80302", "id_number": "123456789"}


def doc(doc_type, status="ok", name=None):
    return SnapshotDocument(uuid.uuid4(), doc_type, name or f"{doc_type}.pdf", status, 1)


# ---- issue key ---------------------------------------------------------------


def test_issue_key_is_stable_and_specific():
    k = issue_key("address_match", "conflict", "address")
    assert k == issue_key("address_match", "conflict", "address", "applicant")
    assert len(k) == 64
    assert k != issue_key("address_match", "conflict", "full_name")
    assert k != issue_key("address_match", "conflict", "address", "co_applicant")


def test_issue_key_refuses_separator():
    with pytest.raises(ValueError):
        issue_key("a|b", "conflict", "address")


# ---- quotes ------------------------------------------------------------------


def test_quote_matching_ignores_whitespace_only():
    page = "Mailing address: 2250 Blake St,\n   Denver, CO 80205\nAccount number"
    assert quote_on_page("Mailing address: 2250 Blake St, Denver, CO 80205", page)
    assert quote_on_page("  Blake   St,\nDenver ", page)
    assert not quote_on_page("2250 blake st", page)  # case matters
    assert not quote_on_page("Denver, CO 80202", page)  # invented text
    assert not quote_on_page("   ", page)


def test_quotes_on_scanned_pages_allow_lookalikes_but_not_other_digits():
    scan = "Mai1ing address; 225O BLAKE ST,\nDenver, C0 80205"
    assert quote_on_page("2250 Blake St, Denver, CO 80205", scan, ocr=True)
    assert not quote_on_page("2250 Blake St, Denver, CO 80205", scan)  # normal pages stay strict
    assert not quote_on_page("Denver, CO 80203", scan, ocr=True)  # another ZIP is never accepted
    assert not quote_on_page("CO", scan, ocr=True)  # too short to mean anything


# ---- deterministic checks ----------------------------------------------------


def test_complete_case_leaves_model_checks_to_agent():
    out = run_rules(CHECKLIST, FULL_FORM, [doc("photo_id"), doc("bank_statement")])
    assert out.findings == []
    assert {i for i, c in out.checks.items() if c.result == CheckResult.CLEAR} == {
        "field_full_name", "field_date_of_birth", "field_address", "field_id_number",
        "doc_photo_id", "doc_proof_of_address"}
    assert out.agent_items == ["name_match", "dob_match", "address_match", "id_number_match"]


def test_missing_field_and_missing_document():
    form = FULL_FORM | {"id_number": "  "}
    out = run_rules(CHECKLIST, form, [doc("photo_id")])
    assert {(f.checklist_item, f.issue_type, f.field) for f in out.findings} == {
        ("field_id_number", "missing_field", "id_number"),
        ("doc_proof_of_address", "missing_document", "proof_of_address"),
    }
    # nothing to compare the address against: not applicable, not a second issue
    assert out.checks["address_match"].result == CheckResult.NOT_APPLICABLE
    assert "address_match" not in out.agent_items
    # empty form field: nothing to compare the photo ID against either
    assert out.checks["id_number_match"].result == CheckResult.NOT_APPLICABLE
    assert "id_number_match" not in out.agent_items
    assert out.agent_items == ["name_match", "dob_match"]


def test_empty_field_wins_over_unreadable_document():
    """The empty field is the issue; an unreadable ID must not also send it to a human."""
    out = run_rules(CHECKLIST, FULL_FORM | {"id_number": ""},
                    [doc("photo_id", status="no_text"), doc("bank_statement")])
    assert out.checks["id_number_match"].result == CheckResult.NOT_APPLICABLE
    assert out.checks["dob_match"].result == CheckResult.NOT_CHECKED


def test_utility_bill_also_proves_address():
    out = run_rules(CHECKLIST, FULL_FORM, [doc("photo_id"), doc("utility_bill")])
    assert out.checks["doc_proof_of_address"].result == CheckResult.CLEAR


def test_unreadable_document_is_not_checked():
    out = run_rules(CHECKLIST, FULL_FORM,
                    [doc("photo_id"), doc("bank_statement", "no_text", "scan.pdf")])
    assert out.checks["doc_proof_of_address"].result == CheckResult.NOT_CHECKED
    assert out.checks["address_match"].result == CheckResult.NOT_CHECKED
    assert "scan.pdf" in out.checks["address_match"].note
    # name_match also reads the bank statement, so it cannot be checked either
    assert out.checks["name_match"].result == CheckResult.NOT_CHECKED
    assert out.agent_items == ["dob_match", "id_number_match"]

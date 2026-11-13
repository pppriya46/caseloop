"""Fixtures for tests that create real cases through the domain services."""

from __future__ import annotations

import io
import uuid
from pathlib import Path

import pytest
from reportlab.pdfgen.canvas import Canvas

from caseloop.core.schemas import Evidence, StagedFinding, StagedProposal
from caseloop.core.storage import LocalStorage
from caseloop.db.models import Reviewer, ReviewAttempt
from caseloop.domain.checklist import seed_checklists
from caseloop.domain.documents.ingest import IncomingFile
from caseloop.domain.review.attempts import check_entry

DEMO = Path(__file__).resolve().parents[2] / "data" / "demo" / "boulder_denver"
DEMO_FORM = {
    "full_name": "Maya Rose Ortiz",
    "date_of_birth": "1990-03-07",
    "address": "1420 Pearl Street, Boulder, CO 80302",
    "id_number": "123456789",
}


@pytest.fixture
def seeded(db):
    seed_checklists(db)
    db.commit()
    return db


@pytest.fixture
def reviewer(seeded):
    r = Reviewer(name="Reviewer", token_hash=uuid.uuid4().hex)
    seeded.add(r)
    seeded.commit()
    return r


@pytest.fixture
def storage(tmp_path):
    return LocalStorage(tmp_path / "storage")


def demo_file(doc_type: str, name: str) -> IncomingFile:
    return IncomingFile(doc_type, name, (DEMO / "docs" / name).read_bytes())


def scanned_pdf(doc_type: str = "bank_statement") -> IncomingFile:
    """A PDF with a picture and no text, like a scan (there is no OCR)."""
    buf = io.BytesIO()
    c = Canvas(buf, invariant=1)
    c.rect(100, 100, 300, 400, fill=1)
    c.showPage()
    c.save()
    return IncomingFile(doc_type, "scan.pdf", buf.getvalue())


def stage(db, attempt_id, *, findings=(), checks=None, proposals=()):
    """Stand-in for the agent's write tools (next chunk): add output to an attempt."""
    a = db.get(ReviewAttempt, attempt_id)
    a.staged_findings = a.staged_findings + [f.model_dump(mode="json") for f in findings]
    a.staged_proposals = a.staged_proposals + [p.model_dump(mode="json") for p in proposals]
    a.check_results = a.check_results | {
        item: check_entry(result, None, "agent") for item, result in (checks or {}).items()
    }
    db.commit()


def address_conflict(statement_id: uuid.UUID) -> StagedFinding:
    return StagedFinding(
        checklist_item="address_match", issue_type="conflict", field="address",
        summary="Form says Boulder; the bank statement is addressed to Denver.",
        evidence=[Evidence(document_version_id=statement_id, page=1,
                           quote="Mailing address: 2250 Blake St, Denver, CO 80205")],
    )


ASK_ADDRESS = StagedProposal(checklist_item="address_match",
                             text="Ask the applicant to confirm their current address.")

"""PDF extraction, document slots and upload validation."""

from __future__ import annotations

import io
import shutil
import uuid
from pathlib import Path

import pytest
from reportlab.pdfgen.canvas import Canvas

from caseloop.core.storage import LocalStorage
from caseloop.db.models import ExtractStatus
from caseloop.domain.documents.extract import extract_pages
from caseloop.domain.documents.ingest import IncomingFile, prepare_documents
from caseloop.domain.documents.slots import apply_slots
from caseloop.domain.errors import InvalidInput

DEMO = Path(__file__).resolve().parents[2] / "data" / "demo" / "boulder_denver" / "docs"
TYPES = ["photo_id", "bank_statement", "utility_bill", "other"]


def _pdf(draw) -> bytes:
    buf = io.BytesIO()
    c = Canvas(buf, invariant=1)
    draw(c)
    c.showPage()
    c.save()
    return buf.getvalue()


# ---- extraction --------------------------------------------------------------


def test_extracts_text_page_by_page():
    e = extract_pages((DEMO / "v1_bank_statement.pdf").read_bytes())
    assert e.status == ExtractStatus.OK
    assert [p["page"] for p in e.pages] == [1, 2]
    assert "Denver" in e.pages[0]["text"] and "Account Activity" in e.pages[1]["text"]


def test_pdf_without_text_is_no_text():
    scan_like = _pdf(lambda c: c.rect(100, 100, 200, 200, fill=1))  # a picture, no text
    e = extract_pages(scan_like)
    assert e.status == ExtractStatus.NO_TEXT
    assert e.pages == [{"page": 1, "text": ""}]


def test_only_pages_without_text_are_sent_to_ocr(monkeypatch):
    from caseloop.domain.documents import extract

    asked = []
    monkeypatch.setattr(extract, "ocr_pages", lambda data, numbers, deadline: (
        asked.append(numbers) or {n: "SCANNED" for n in numbers}, True))
    e = extract_pages(_pdf(lambda c: c.rect(100, 100, 200, 200, fill=1)))
    assert e.status == ExtractStatus.OK and e.pages == [{"page": 1, "text": "SCANNED", "ocr": True}]
    e = extract_pages((DEMO / "v1_bank_statement.pdf").read_bytes())
    assert asked == [[1], []] and not any("ocr" in p for p in e.pages)


def test_scan_with_a_digital_footer_is_read_with_ocr(monkeypatch):
    from caseloop.domain.documents import extract

    def page(c):
        c.rect(100, 100, 200, 200, fill=1)
        c.drawString(72, 40, "Scanned with MyScanner")

    monkeypatch.setattr(extract, "ocr_pages", lambda data, numbers, deadline: (
        {1: "Account holder: Maya Ortiz, 2250 Blake St, Denver. Scanned with MyScanner"}, True))
    e = extract_pages(_pdf(page))
    assert e.pages[0]["ocr"] and "Denver" in e.pages[0]["text"]
    # a short page that OCR reads the same way keeps its own, exact text
    monkeypatch.setattr(extract, "ocr_pages", lambda data, numbers, deadline: ({1: "Scanned w1th MyScanner"}, True))
    assert extract_pages(_pdf(page)).pages == [{"page": 1, "text": "Scanned with MyScanner"}]


def test_half_read_scan_is_left_to_a_person(monkeypatch):
    from caseloop.domain.documents import extract

    monkeypatch.setattr(extract, "ocr_pages", lambda data, numbers, deadline: ({1: "SCANNED"}, False))
    e = extract_pages(_pdf(lambda c: c.rect(100, 100, 200, 200, fill=1)))
    assert e.status == ExtractStatus.NO_TEXT and e.error


def test_ocr_stops_when_the_upload_is_out_of_time(monkeypatch):
    from caseloop.domain.documents import ocr

    monkeypatch.setattr(ocr, "available", lambda: True)
    assert ocr.ocr_pages(b"", [1], deadline=0.0) == ({}, False)


@pytest.mark.skipif(not shutil.which("tesseract"), reason="tesseract is not installed")
def test_ocr_reads_a_scanned_page():
    scans = Path(__file__).resolve().parents[2] / "data" / "eval" / "scans"
    e = extract_pages((scans / "sc_seen_addr_house_fixes_1" / "docs" / "v1_photo_id.pdf").read_bytes())
    assert e.status == ExtractStatus.OK and e.pages[0]["ocr"] and "Date of birth" in e.pages[0]["text"]


def test_broken_pdf_is_failed():
    e = extract_pages(b"%PDF-1.7 this is not really a pdf")
    assert e.status == ExtractStatus.FAILED and e.pages == [] and e.error


def test_nul_characters_are_removed():
    e = extract_pages(_pdf(lambda c: c.drawString(72, 700, "A\x00B")))
    assert "\x00" not in e.pages[0]["text"]


# ---- slots -------------------------------------------------------------------


def test_same_type_replaces_other_is_added():
    a, b, c, d, e = (uuid.uuid4() for _ in range(5))
    previous = [(a, "photo_id"), (b, "bank_statement"), (c, "other")]
    new = [(d, "bank_statement"), (e, "other")]
    assert apply_slots(previous, new) == [a, c, d, e]


def test_two_files_for_one_slot_in_one_upload_is_refused():
    with pytest.raises(InvalidInput):
        apply_slots([], [(uuid.uuid4(), "photo_id"), (uuid.uuid4(), "photo_id")])
    # but several "other" files are fine
    assert len(apply_slots([], [(uuid.uuid4(), "other"), (uuid.uuid4(), "other")])) == 2


# ---- ingest ------------------------------------------------------------------


def test_prepare_stores_and_extracts(tmp_path):
    storage = LocalStorage(tmp_path)
    data = (DEMO / "v1_photo_id.pdf").read_bytes()
    [doc] = prepare_documents(storage, uuid.uuid4(),
                              [IncomingFile("photo_id", "../../id.pdf", data)], TYPES)
    assert doc.filename == "id.pdf"  # path parts stripped
    assert doc.extract_status == ExtractStatus.OK and doc.size_bytes == len(data)
    assert storage.get(doc.storage_key) == data


@pytest.mark.parametrize(
    "files, message",
    [
        ([], "at least one"),
        ([IncomingFile("passport", "a.pdf", b"%PDF-1.7")], "unknown doc_type"),
        ([IncomingFile("photo_id", "a.txt", b"hello")], "not a PDF"),
        ([IncomingFile("photo_id", "a.pdf", b"%PDF-"), IncomingFile("photo_id", "b.pdf", b"%PDF-")],
         "more than one file"),
    ],
)
def test_bad_uploads_store_nothing(tmp_path, files, message):
    with pytest.raises(InvalidInput, match=message):
        prepare_documents(LocalStorage(tmp_path), uuid.uuid4(), files, TYPES)
    assert not any(tmp_path.rglob("*.pdf"))

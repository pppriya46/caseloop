"""Page-by-page text extraction with pypdf. Runs at upload, before the insert.

Pages without text, or with almost none, are read with OCR when Tesseract is installed
(ocr.py). Scanner apps often add one line of real text, such as a footer, to a page that is
otherwise a picture. Pages read this way carry "ocr": true.

Result status (document_versions.extract_status):
- ok       at least one page has text
- no_text  the PDF opened but no page has text (a scan OCR could not read, or no OCR installed)
- failed   the PDF could not be read at all (corrupt, encrypted, too many pages)

A document that is not "ok" can never make a check "clear" (see rules.py), so
an unreadable upload never resolves an issue.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from io import BytesIO

from pypdf import PdfReader

from caseloop.db.models import ExtractStatus
from caseloop.domain.documents.ocr import UPLOAD_BUDGET_S, ocr_pages

MAX_PAGES = 50
SPARSE_TEXT = 100  # fewer characters than this: probably a scan with a footer

# pypdf warns loudly about slightly malformed PDFs; those are not our errors.
logging.getLogger("pypdf").setLevel(logging.ERROR)


@dataclass(frozen=True)
class Extraction:
    status: ExtractStatus
    pages: list[dict] = field(default_factory=list)  # [{"page": 1, "text": "...", "ocr": True only for scans}], 1-based
    error: str | None = None


def _clean(text: str | None) -> str:
    # Postgres JSONB cannot store NUL characters.
    return (text or "").replace("\x00", "").strip()


def extract_pages(data: bytes, ocr_deadline: float | None = None) -> Extraction:
    """ocr_deadline (time.monotonic()) is shared by all files of one upload."""
    if ocr_deadline is None:
        ocr_deadline = time.monotonic() + UPLOAD_BUDGET_S
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            return Extraction(ExtractStatus.FAILED, error="encrypted")
        if len(reader.pages) > MAX_PAGES:
            return Extraction(ExtractStatus.FAILED, error=f"more than {MAX_PAGES} pages")
        pages = [
            {"page": n, "text": _clean(page.extract_text())}
            for n, page in enumerate(reader.pages, start=1)
        ]
    except Exception as exc:  # pypdf raises many different types on bad input
        return Extraction(ExtractStatus.FAILED, error=type(exc).__name__)

    scanned, complete = ocr_pages(data, [p["page"] for p in pages if len(p["text"]) < SPARSE_TEXT], ocr_deadline)
    for p in pages:
        found = scanned.get(p["page"], "")
        if found and (not p["text"] or len(found) > 2 * len(p["text"])):  # else the real text is fine
            p |= {"text": found, "ocr": True}

    if not complete:
        return Extraction(ExtractStatus.NO_TEXT, pages, error="some scanned pages could not be read")
    if not any(p["text"] for p in pages):
        return Extraction(ExtractStatus.NO_TEXT, pages)
    return Extraction(ExtractStatus.OK, pages)

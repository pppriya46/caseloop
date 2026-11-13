"""Page-by-page text extraction with pypdf. Runs at upload, before the insert.

Result status (document_versions.extract_status):
- ok       at least one page has text
- no_text  the PDF opened but no page has text (e.g. a scan; there is no OCR)
- failed   the PDF could not be read at all (corrupt, encrypted, too many pages)

A document that is not "ok" can never make a check "clear" (see rules.py), so
an unreadable upload never resolves an issue.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from io import BytesIO

from pypdf import PdfReader

from caseloop.db.models import ExtractStatus

MAX_PAGES = 50

# pypdf warns loudly about slightly malformed PDFs; those are not our errors.
logging.getLogger("pypdf").setLevel(logging.ERROR)


@dataclass(frozen=True)
class Extraction:
    status: ExtractStatus
    pages: list[dict] = field(default_factory=list)  # [{"page": 1, "text": "..."}], 1-based
    error: str | None = None


def _clean(text: str | None) -> str:
    # Postgres JSONB cannot store NUL characters.
    return (text or "").replace("\x00", "").strip()


def extract_pages(data: bytes) -> Extraction:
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

    if not any(p["text"] for p in pages):
        return Extraction(ExtractStatus.NO_TEXT, pages)
    return Extraction(ExtractStatus.OK, pages)

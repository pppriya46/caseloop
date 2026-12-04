"""Issue keys and quote matching (DESIGN.md, "Issue key" and "Quotes")."""

from __future__ import annotations

import hashlib
import re

from caseloop.core.schemas import DEFAULT_SUBJECT

_WS = re.compile(r"\s+")


def issue_key(checklist_item: str, issue_type: str, field: str, subject: str = DEFAULT_SUBJECT) -> str:
    """sha256(checklist_item | issue_type | field | subject).

    Evidence and document ids are never part of the key, so the same problem
    keeps the same key across uploads and reviews.
    """
    for part in (checklist_item, issue_type, field, subject):
        if "|" in part:
            raise ValueError(f"'|' is not allowed in issue key parts: {part!r}")
    return hashlib.sha256(f"{checklist_item}|{issue_type}|{field}|{subject}".encode()).hexdigest()


def normalize_ws(text: str) -> str:
    return _WS.sub(" ", text).strip()


# Characters OCR often mixes up. Different digits stay different: 80205 never matches 80203.
_OCR_LOOKALIKES = str.maketrans({"O": "0", "Q": "0", "I": "1", "L": "1", "|": "1", "S": "5", "B": "8", "Z": "2"})


def _ocr_form(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper().translate(_OCR_LOOKALIKES))


def quote_on_page(quote: str, page_text: str, *, ocr: bool = False) -> bool:
    """True if the quote appears on the page, ignoring whitespace and line breaks.

    Letter case and punctuation must match: a quote is a quote. Only on scanned pages
    (ocr=True) are case, punctuation and look-alike characters (O/0, l/1, S/5) ignored.
    """
    if ocr:
        q = _ocr_form(quote)
        return len(q) >= 4 and q in _ocr_form(page_text)
    q = normalize_ws(quote)
    return bool(q) and q in normalize_ws(page_text)

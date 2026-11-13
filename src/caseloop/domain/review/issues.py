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


def quote_on_page(quote: str, page_text: str) -> bool:
    """True if the quote appears on the page, ignoring whitespace and line breaks.

    Letter case and punctuation must match: a quote is a quote.
    """
    q = normalize_ws(quote)
    return bool(q) and q in normalize_ws(page_text)

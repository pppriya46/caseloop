"""Document slots (DESIGN.md, "Document slots").

A new snapshot replaces any earlier document of the same doc_type; "other"
documents are added instead. Earlier versions stay in history (the
document_versions rows are never deleted), they just stop being part of the
newest snapshot.
"""

from __future__ import annotations

import uuid
from collections import Counter

from caseloop.domain.errors import InvalidInput

OTHER = "other"


def check_one_per_slot(doc_types: list[str]) -> None:
    """One request may not upload two files for the same slot: which would win?"""
    dupes = sorted(t for t, n in Counter(doc_types).items() if n > 1 and t != OTHER)
    if dupes:
        raise InvalidInput(f"more than one file for doc_type {', '.join(dupes)} in one upload")


def apply_slots(
    previous: list[tuple[uuid.UUID, str]], new: list[tuple[uuid.UUID, str]]
) -> list[uuid.UUID]:
    """Document ids of the next snapshot. Both inputs are (id, doc_type) pairs, in order."""
    check_one_per_slot([t for _, t in new])
    replaced = {t for _, t in new if t != OTHER}
    kept = [doc_id for doc_id, t in previous if t == OTHER or t not in replaced]
    return kept + [doc_id for doc_id, _ in new]

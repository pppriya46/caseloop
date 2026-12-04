"""Prepare uploaded PDFs, OUTSIDE any database transaction (DESIGN.md A.1 / B.1).

Validate every file first, so a bad request stores nothing. Then for each file:
hash it, extract its text, and store it under its immutable key. The returned
PreparedDocument has everything the document_versions row needs, so the row can
be inserted complete and never updated.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from pathlib import PurePath

from caseloop.core.storage import Storage, document_key, sha256_hex
from caseloop.db.models import DocumentVersion, ExtractStatus
from caseloop.domain.documents.extract import extract_pages
from caseloop.domain.documents.ocr import UPLOAD_BUDGET_S
from caseloop.domain.documents.slots import check_one_per_slot
from caseloop.domain.errors import InvalidInput

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_FILES_PER_REQUEST = 10


@dataclass(frozen=True)
class IncomingFile:
    doc_type: str
    filename: str
    data: bytes


@dataclass(frozen=True)
class PreparedDocument:
    id: uuid.UUID
    doc_type: str
    filename: str
    storage_key: str
    sha256: str
    size_bytes: int
    pages: list[dict]
    extract_status: ExtractStatus

    def to_row(self, case_id: uuid.UUID, uploaded_by: uuid.UUID) -> DocumentVersion:
        return DocumentVersion(
            id=self.id,
            case_id=case_id,
            doc_type=self.doc_type,
            filename=self.filename,
            storage_key=self.storage_key,
            sha256=self.sha256,
            size_bytes=self.size_bytes,
            pages=self.pages,
            extract_status=self.extract_status,
            uploaded_by=uploaded_by,
        )


def _safe_filename(name: str) -> str:
    base = PurePath(name.replace("\\", "/")).name.strip()
    if not base:
        raise InvalidInput("empty filename")
    return base[:255]


def validate_files(files: list[IncomingFile], allowed_doc_types: list[str]) -> None:
    if not files:
        raise InvalidInput("at least one PDF is required")
    if len(files) > MAX_FILES_PER_REQUEST:
        raise InvalidInput(f"at most {MAX_FILES_PER_REQUEST} files per upload")
    for f in files:
        if f.doc_type not in allowed_doc_types:
            raise InvalidInput(f"unknown doc_type {f.doc_type!r}; allowed: {allowed_doc_types}")
        if len(f.data) > MAX_FILE_BYTES:
            raise InvalidInput(f"{f.filename}: larger than {MAX_FILE_BYTES // (1024 * 1024)} MB")
        if not f.data.startswith(b"%PDF-"):
            raise InvalidInput(f"{f.filename}: not a PDF")
        _safe_filename(f.filename)
    check_one_per_slot([f.doc_type for f in files])


def prepare_documents(
    storage: Storage, case_id: uuid.UUID, files: list[IncomingFile], allowed_doc_types: list[str]
) -> list[PreparedDocument]:
    validate_files(files, allowed_doc_types)
    prepared = []
    ocr_deadline = time.monotonic() + UPLOAD_BUDGET_S
    for f in files:
        doc_id = uuid.uuid4()
        sha = sha256_hex(f.data)
        extraction = extract_pages(f.data, ocr_deadline)
        key = document_key(case_id, doc_id, sha)
        storage.put(key, f.data)
        prepared.append(
            PreparedDocument(
                id=doc_id,
                doc_type=f.doc_type,
                filename=_safe_filename(f.filename),
                storage_key=key,
                sha256=sha,
                size_bytes=len(f.data),
                pages=extraction.pages,
                extract_status=extraction.status,
            )
        )
    return prepared

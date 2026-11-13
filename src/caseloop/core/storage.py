"""Where uploaded PDFs live: a local folder in development, a GCS bucket in the cloud.

Keys are immutable: a key is written once and never overwritten. The key is
built from IDs generated *before* the database transaction (DESIGN.md,
transactions A and B store the file first), so it never depends on the case
version number, which is only known inside the transaction:

    cases/{case_id}/documents/{document_version_id}/{sha256}.pdf

Writing the same key again is treated as success if the bytes are identical (a
retried upload), and as an error otherwise.

Choose the backend with STORAGE=local|gcs. GCS needs GCS_BUCKET and
GOOGLE_APPLICATION_CREDENTIALS. The service account only has object
permissions, so this code never reads bucket metadata.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from pathlib import Path
from typing import Protocol

from caseloop.core import config

_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class StorageError(RuntimeError):
    pass


class KeyConflict(StorageError):
    """The key already holds different bytes. Keys are immutable."""


class ObjectNotFound(StorageError):
    pass


def document_key(case_id: uuid.UUID, document_version_id: uuid.UUID, sha256: str) -> str:
    if not _SHA256.match(sha256):
        raise ValueError("sha256 must be 64 lowercase hex characters")
    return f"cases/{case_id}/documents/{document_version_id}/{sha256}.pdf"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _check_key(key: str) -> str:
    if not _KEY.match(key) or ".." in key.split("/"):
        raise ValueError(f"invalid storage key: {key!r}")
    return key


class Storage(Protocol):
    def put(self, key: str, data: bytes, content_type: str = "application/pdf") -> None: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...


class LocalStorage:
    """Files under a folder on disk (default: .local_storage/ in the repo, git-ignored)."""

    def __init__(self, root: Path | str):
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        return self.root / _check_key(key)

    def put(self, key: str, data: bytes, content_type: str = "application/pdf") -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        tmp.write_bytes(data)
        try:
            # link() fails if the target exists, so a key is never overwritten,
            # and a reader never sees a half-written file.
            path.hardlink_to(tmp)
        except FileExistsError:
            if path.read_bytes() != data:
                raise KeyConflict(key) from None
        finally:
            tmp.unlink(missing_ok=True)

    def get(self, key: str) -> bytes:
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError:
            raise ObjectNotFound(key) from None

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()


class GCSStorage:
    """Objects in a Google Cloud Storage bucket."""

    def __init__(self, bucket: str, client=None):
        if client is None:
            from google.cloud import storage as gcs  # imported only when GCS is used

            client = gcs.Client()
        # client.bucket() does not call the API, so no bucket-level permission is needed.
        self._bucket = client.bucket(bucket)

    def put(self, key: str, data: bytes, content_type: str = "application/pdf") -> None:
        from google.api_core.exceptions import PreconditionFailed

        blob = self._bucket.blob(_check_key(key))
        try:
            # if_generation_match=0: only create, never overwrite.
            blob.upload_from_string(data, content_type=content_type, if_generation_match=0)
        except PreconditionFailed:
            if self.get(key) != data:
                raise KeyConflict(key) from None

    def get(self, key: str) -> bytes:
        from google.api_core.exceptions import NotFound

        try:
            return self._bucket.blob(_check_key(key)).download_as_bytes()
        except NotFound:
            raise ObjectNotFound(key) from None

    def exists(self, key: str) -> bool:
        return self._bucket.blob(_check_key(key)).exists()


def _resolve_credentials_path() -> None:
    """Make a relative GOOGLE_APPLICATION_CREDENTIALS (as in .env) relative to the repo root."""
    import os

    creds = config.get("GOOGLE_APPLICATION_CREDENTIALS")
    if creds and not Path(creds).is_absolute():
        os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = str(config.ROOT / creds)


def make_storage() -> Storage:
    backend = (config.get("STORAGE", "local") or "local").lower()
    if backend == "local":
        return LocalStorage(config.get("LOCAL_STORAGE_DIR", str(config.ROOT / ".local_storage")))
    if backend == "gcs":
        bucket = config.get("GCS_BUCKET")
        if not bucket:
            raise StorageError("STORAGE=gcs needs GCS_BUCKET")
        _resolve_credentials_path()
        return GCSStorage(bucket)
    raise StorageError(f"unknown STORAGE backend: {backend!r} (use local or gcs)")

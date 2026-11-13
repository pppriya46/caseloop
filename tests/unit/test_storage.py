"""Storage: immutable keys, safe paths, and backend selection.

GCS is tested with a small fake client here (no network). A live GCS check is
in tests/integration/test_storage_gcs.py and only runs when RUN_GCS_TESTS=1.
"""

from __future__ import annotations

import uuid

import pytest

from caseloop.core import storage as st


def _key():
    return st.document_key(uuid.uuid4(), uuid.uuid4(), st.sha256_hex(b"pdf"))


def test_document_key_format():
    case_id, doc_id = uuid.uuid4(), uuid.uuid4()
    sha = st.sha256_hex(b"hello")
    assert st.document_key(case_id, doc_id, sha) == f"cases/{case_id}/documents/{doc_id}/{sha}.pdf"
    with pytest.raises(ValueError):
        st.document_key(case_id, doc_id, "not-a-hash")


def test_local_put_get_exists(tmp_path):
    s = st.LocalStorage(tmp_path)
    key = _key()
    assert not s.exists(key)
    s.put(key, b"%PDF-1.7 one")
    assert s.exists(key)
    assert s.get(key) == b"%PDF-1.7 one"


def test_local_same_bytes_again_is_ok_different_bytes_is_refused(tmp_path):
    s = st.LocalStorage(tmp_path)
    key = _key()
    s.put(key, b"A")
    s.put(key, b"A")  # retried upload: fine
    with pytest.raises(st.KeyConflict):
        s.put(key, b"B")
    assert s.get(key) == b"A"
    assert not list(tmp_path.rglob("*.tmp"))  # no temp files left behind


def test_local_missing_key(tmp_path):
    with pytest.raises(st.ObjectNotFound):
        st.LocalStorage(tmp_path).get(_key())


@pytest.mark.parametrize("bad", ["../escape.pdf", "cases/../../x", "/abs/path", "a//b", "", "a/./b"])
def test_unsafe_keys_are_refused(tmp_path, bad):
    with pytest.raises(ValueError):
        st.LocalStorage(tmp_path).put(bad, b"x")


# ---- GCS with a fake client ------------------------------------------------


class _FakeBlob:
    def __init__(self, store, name):
        self.store, self.name = store, name

    def upload_from_string(self, data, content_type, if_generation_match):
        from google.api_core.exceptions import PreconditionFailed

        assert if_generation_match == 0
        if self.name in self.store:
            raise PreconditionFailed("exists")
        self.store[self.name] = data

    def download_as_bytes(self):
        from google.api_core.exceptions import NotFound

        if self.name not in self.store:
            raise NotFound("missing")
        return self.store[self.name]

    def exists(self):
        return self.name in self.store


class _FakeBucket:
    def __init__(self):
        self.store = {}

    def blob(self, name):
        return _FakeBlob(self.store, name)


class _FakeClient:
    def __init__(self):
        self.buckets = {}

    def bucket(self, name):
        return self.buckets.setdefault(name, _FakeBucket())


def test_gcs_immutable_keys_with_fake_client():
    s = st.GCSStorage("b", client=_FakeClient())
    key = _key()
    s.put(key, b"A")
    s.put(key, b"A")
    with pytest.raises(st.KeyConflict):
        s.put(key, b"B")
    assert s.get(key) == b"A" and s.exists(key)
    with pytest.raises(st.ObjectNotFound):
        s.get(_key())


# ---- backend selection -------------------------------------------------------


def test_make_storage_local(monkeypatch, tmp_path):
    monkeypatch.setenv("STORAGE", "local")
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(tmp_path))
    s = st.make_storage()
    assert isinstance(s, st.LocalStorage) and s.root == tmp_path.resolve()


def test_make_storage_rejects_unknown_backend(monkeypatch):
    monkeypatch.setenv("STORAGE", "s3")
    with pytest.raises(st.StorageError):
        st.make_storage()

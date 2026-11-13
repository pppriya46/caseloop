"""Live check against the real GCS bucket. Skipped unless RUN_GCS_TESTS=1.

Writes one tiny object under tests/ in the bucket and leaves it there (keys are
immutable, and nothing in the app deletes objects).
"""

from __future__ import annotations

import os
import uuid

import pytest

from caseloop.core import storage as st

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_GCS_TESTS") != "1", reason="set RUN_GCS_TESTS=1 to hit the real bucket"
)


def test_gcs_round_trip_and_no_overwrite(monkeypatch):
    monkeypatch.setenv("STORAGE", "gcs")
    s = st.make_storage()
    assert isinstance(s, st.GCSStorage)
    key = f"tests/{uuid.uuid4()}.txt"
    s.put(key, b"caseloop gcs test", content_type="text/plain")
    assert s.exists(key)
    assert s.get(key) == b"caseloop gcs test"
    with pytest.raises(st.KeyConflict):
        s.put(key, b"different", content_type="text/plain")

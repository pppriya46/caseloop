"""Structured JSON logs: context fields on every line, secret-looking fields dropped."""

from __future__ import annotations

import json
import logging
import uuid

from caseloop.core.log import JsonFormatter, get_logger, log_context


def test_context_and_secret_fields(caplog):
    caplog.set_level(logging.INFO)
    job = uuid.uuid4()
    with log_context(job_id=job, case_id="c1", version=2):
        with log_context(attempt_id="a1"):
            get_logger("t").info("tool_call", tool="read_document", duration_ms=4.2,
                                 api_key="AIza-secret", attempt_token="x.y")
        get_logger("t").info("after_inner")

    lines = [json.loads(JsonFormatter().format(r)) for r in caplog.records]
    first, second = lines
    assert first["event"] == "tool_call" and first["job_id"] == str(job)
    assert (first["version"], first["attempt_id"], first["tool"]) == (2, "a1", "read_document")
    assert "api_key" not in first and "attempt_token" not in first
    assert "attempt_id" not in second and second["case_id"] == "c1"  # inner context ended

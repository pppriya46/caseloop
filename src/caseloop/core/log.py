"""Structured JSON logs: one JSON object per line on stderr.

Every line carries the review context when there is one:
    case_id, version, job_id, attempt_id   (set once per review with log_context)
    tool, duration_ms, error_category      (passed per line where they apply)

    from caseloop.core.log import get_logger, log_context
    log = get_logger(__name__)
    with log_context(job_id=job.id, case_id=job.case_id, version=3):
        log.info("attempt_started", attempt_no=1)

The context lives in contextvars, so concurrent asyncio tasks keep their own.
Values are never secrets: tokens and API keys are not passed to the logger, and
any field whose name looks secret is dropped as a safeguard.
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import logging
import sys
import uuid
from datetime import UTC, datetime
from typing import Any

_CONTEXT: contextvars.ContextVar[dict[str, Any]] = contextvars.ContextVar("log_context", default={})
_SECRET_WORDS = ("token", "secret", "password", "api_key", "authorization")
_configured = False


def _clean(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


@contextlib.contextmanager
def log_context(**fields: Any):
    """Add fields to every log line inside the block (nested blocks add more)."""
    token = _CONTEXT.set({**_CONTEXT.get(), **{k: _clean(v) for k, v in fields.items()
                                               if v is not None}})
    try:
        yield
    finally:
        _CONTEXT.reset(token)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "event": record.getMessage(),
        }
        line.update(getattr(record, "ctx", {}))
        line.update(getattr(record, "fields", {}))
        if record.exc_info:
            line["exc"] = self.formatException(record.exc_info)
        line = {k: v for k, v in line.items()
                if not any(w in k.lower() for w in _SECRET_WORDS)}
        return json.dumps(line, default=str, ensure_ascii=False)


class Logger:
    """A thin wrapper: log.info("event_name", key=value, ...)."""

    def __init__(self, name: str):
        self._log = logging.getLogger(name)

    def _emit(self, level: int, event: str, exc_info: bool = False, **fields: Any) -> None:
        if self._log.isEnabledFor(level):
            self._log.log(level, event, exc_info=exc_info, extra={
                "ctx": _CONTEXT.get(), "fields": {k: _clean(v) for k, v in fields.items()}})

    def debug(self, event: str, **fields: Any) -> None:
        self._emit(logging.DEBUG, event, **fields)

    def info(self, event: str, **fields: Any) -> None:
        self._emit(logging.INFO, event, **fields)

    def warning(self, event: str, **fields: Any) -> None:
        self._emit(logging.WARNING, event, **fields)

    def error(self, event: str, exc_info: bool = False, **fields: Any) -> None:
        self._emit(logging.ERROR, event, exc_info=exc_info, **fields)


def get_logger(name: str) -> Logger:
    return Logger(name)


def setup_logging(level: str = "INFO") -> None:
    """Called once by each process entry point (worker, relay). Idempotent."""
    global _configured
    if _configured:
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    for noisy in ("httpx", "httpx2", "aiormq", "aio_pika", "mcp", "google_genai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _configured = True

"""Crash points for the Phase 4 failure tests (PLAN.md, "Tests and failure injection").

Set CRASH_AT to one of the names below and the process dies at that point,
abruptly, like `kill -9`: no cleanup, no ack, no commit. Unset (the default),
crash_point() does nothing.

    after_commit_before_ack  worker: the review's outcome is committed, the
                             RabbitMQ message is not acknowledged yet
    mid_review               worker: after the agent's 2nd tool call
    relay_after_publish      relay: RabbitMQ confirmed the message, but the
                             outbox row is not marked published yet

Only ever set it on a throwaway container in a test (the failure-test script
starts one with `docker compose run`), never in .env.
"""

from __future__ import annotations

import os
import sys

from caseloop.core import config
from caseloop.core.log import get_logger

CRASH_POINTS = ("after_commit_before_ack", "mid_review", "relay_after_publish")
CRASH_EXIT_CODE = 137  # what `docker kill` (SIGKILL) gives, so both look the same
MID_REVIEW_AFTER_TOOL_CALLS = 2

log = get_logger("caseloop.crash")


def crash_at() -> str | None:
    """The configured crash point; a typo fails loudly instead of never crashing."""
    value = config.CRASH_AT
    if value is not None and value not in CRASH_POINTS:
        raise ValueError(f"Unknown CRASH_AT {value!r} (expected one of {', '.join(CRASH_POINTS)})")
    return value


def crash_point(name: str) -> None:
    if name not in CRASH_POINTS:
        raise ValueError(f"unknown crash point {name!r}")
    if crash_at() == name:
        log.warning("crash_injected", point=name)
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(CRASH_EXIT_CODE)

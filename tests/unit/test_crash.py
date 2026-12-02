"""CRASH_AT crash points (core/crash.py): off by default, exact names only."""

from __future__ import annotations

import pytest

from caseloop.core import config, crash


class Crashed(BaseException):
    pass


@pytest.fixture
def exits(monkeypatch):
    codes = []

    def fake_exit(code):
        codes.append(code)
        raise Crashed

    monkeypatch.setattr(crash.os, "_exit", fake_exit)
    return codes


def test_off_by_default(monkeypatch, exits):
    monkeypatch.setattr(config, "CRASH_AT", None)
    for name in crash.CRASH_POINTS:
        crash.crash_point(name)
    assert exits == []


def test_crashes_only_at_the_named_point(monkeypatch, exits):
    monkeypatch.setattr(config, "CRASH_AT", "mid_review")
    crash.crash_point("after_commit_before_ack")
    crash.crash_point("relay_after_publish")
    with pytest.raises(Crashed):
        crash.crash_point("mid_review")
    assert exits == [137]


def test_a_typo_fails_loudly(monkeypatch, exits):
    monkeypatch.setattr(config, "CRASH_AT", "after_commit")
    with pytest.raises(ValueError, match="Unknown CRASH_AT"):
        crash.crash_point("mid_review")
    with pytest.raises(ValueError, match="unknown crash point"):
        crash.crash_point("nowhere")

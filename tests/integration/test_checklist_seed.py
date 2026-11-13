"""Seeding the checklists table: insert once, verify after, refuse silent edits."""

from __future__ import annotations

import shutil

import pytest
from sqlalchemy import select

from caseloop.db.models import Checklist
from caseloop.domain.checklist import ChecklistMismatch, load_checklist, seed_checklists
from caseloop.domain.checklist.loader import CHECKLIST_DIR


@pytest.fixture
def checklist_dir(tmp_path):
    shutil.copy(CHECKLIST_DIR / "account_v1.yaml", tmp_path)
    return tmp_path


def test_seed_inserts_then_is_a_no_op(db, checklist_dir):
    assert seed_checklists(db, checklist_dir) == ["account_v1"]
    assert seed_checklists(db, checklist_dir) == []

    row = db.scalar(select(Checklist).where(Checklist.version == "account_v1"))
    loaded = load_checklist()
    assert row.content_sha256 == loaded.sha256
    assert row.content == loaded.content


def test_comment_only_edit_is_accepted(db, checklist_dir):
    seed_checklists(db, checklist_dir)
    path = checklist_dir / "account_v1.yaml"
    path.write_text("# reviewed again on Nov 13\n" + path.read_text())
    assert seed_checklists(db, checklist_dir) == []


def test_edit_without_new_version_is_refused(db, checklist_dir):
    seed_checklists(db, checklist_dir)
    path = checklist_dir / "account_v1.yaml"
    path.write_text(path.read_text().replace("Ignore spaces and dashes.", "Ignore spaces."))
    with pytest.raises(ChecklistMismatch, match="new version"):
        seed_checklists(db, checklist_dir)

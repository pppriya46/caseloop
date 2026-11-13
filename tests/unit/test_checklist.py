"""Checklist YAML: validation and the content hash."""

from __future__ import annotations

import pytest
import yaml
from pydantic import ValidationError

from caseloop.domain.checklist import ItemKind, load_checklist
from caseloop.domain.checklist.loader import CHECKLIST_DIR, parse_checklist


def _raw() -> dict:
    return yaml.safe_load((CHECKLIST_DIR / "account_v1.yaml").read_text())


def _parse(raw: dict):
    return parse_checklist(yaml.safe_dump(raw))


def test_account_v1_loads():
    c = load_checklist("account_v1")
    assert c.definition.version == "account_v1"
    assert len(c.sha256) == 64
    kinds = {i.kind for i in c.definition.items}
    assert kinds == set(ItemKind)


def test_each_item_checks_one_thing():
    # One result per item: a requirement item must not bundle several requirements.
    c = load_checklist().definition
    fields = [(i.kind, i.field) for i in c.items]
    assert len(fields) == len(set(fields))


def test_hash_ignores_comments_and_formatting():
    text = (CHECKLIST_DIR / "account_v1.yaml").read_text()
    reformatted = "# a new comment\n" + yaml.safe_dump(yaml.safe_load(text), indent=4)
    assert parse_checklist(reformatted).sha256 == load_checklist().sha256


def test_hash_changes_when_meaning_changes():
    raw = _raw()
    raw["items"][-1]["guidance"] = "Something else."
    assert _parse(raw).sha256 != load_checklist().sha256


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda r: r["items"].append(dict(r["items"][0])), "duplicate item"),
        (lambda r: r["items"][0].update(field="nickname"), "unknown field"),
        (lambda r: r["items"][4].update(accepted_doc_types=["passport"]), "unknown doc_types"),
        (lambda r: r["items"][4].update(accepted_doc_types=[]), "needs accepted_doc_types"),
        (lambda r: r["items"][6].update(compare_doc_types=[]), "needs compare_doc_types"),
        (lambda r: r["doc_types"].remove("other"), "must include 'other'"),
        (lambda r: r["items"][0].update(typo_key=1), "Extra inputs"),
        (lambda r: r["items"][0].update(kind="vibes"), "kind"),
    ],
)
def test_invalid_checklists_are_rejected(mutate, message):
    raw = _raw()
    mutate(raw)
    with pytest.raises(ValidationError, match=message):
        _parse(raw)


def test_file_name_must_match_version(tmp_path):
    raw = _raw()
    (tmp_path / "account_v9.yaml").write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError, match="declares version"):
        load_checklist("account_v9", tmp_path)

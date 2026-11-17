"""The synthetic-case generator: valid answer keys, deterministic output."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from caseloop.domain.checklist import load_checklist

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "gen_cases.py"
spec = importlib.util.spec_from_file_location("gen_cases", SCRIPT)
gen = importlib.util.module_from_spec(spec)
sys.modules["gen_cases"] = gen  # dataclasses look their module up here
spec.loader.exec_module(gen)


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    out = tmp_path_factory.mktemp("demo")
    gen.main(["demo", "--out", str(out)])
    return out / "boulder_denver"


def test_demo_files(demo):
    case = json.loads((demo / "case.json").read_text())
    for step in case["steps"]:
        for u in step["uploads"]:
            assert (demo / u["file"]).read_bytes().startswith(b"%PDF")
    assert case["application_fields"]["address"].endswith("Boulder, CO 80302")


def test_demo_answer_key_matches_the_story(demo):
    key = json.loads((demo / "answer_key.json").read_text())
    items = {i.id for i in load_checklist().definition.items}
    step1, step2 = key["steps"]

    assert set(step1["checks"]) == items  # every item has an expected result
    assert {k for k, v in step1["checks"].items() if v == "issue"} == {"address_match"}
    [issue] = step1["open_issues"]
    assert (issue["issue_type"], issue["field"]) == ("conflict", "address")
    assert issue["evidence"][0]["page"] == 1 and "Denver" in issue["evidence"][0]["quote"]

    assert set(step2["checks"].values()) == {"clear"}
    assert step2["open_issues"] == [] and step2["resolved"] == ["address_match"]


def test_output_is_deterministic(demo, tmp_path):
    gen.main(["demo", "--out", str(tmp_path)])
    again = tmp_path / "boulder_denver"
    for f in sorted(demo.rglob("*")):
        if f.is_file():
            assert f.read_bytes() == (again / f.relative_to(demo)).read_bytes(), f.name


def test_answer_key_quote_must_exist(tmp_path):
    seq = gen.demo_boulder_denver()
    seq.steps[0].issues[0].evidence[0]["quote"] = "Mailing address: 999 Nowhere Rd"
    with pytest.raises(ValueError, match="not found"):
        gen.write_sequence(seq, tmp_path)


def test_resolved_list_must_match_disappearing_issues(tmp_path):
    seq = gen.demo_boulder_denver()
    seq.steps[1].resolved = []
    with pytest.raises(ValueError, match="resolved"):
        gen.write_sequence(seq, tmp_path)


# ------------------------------------------------------------------ eval set


@pytest.fixture(scope="module")
def dev(tmp_path_factory):
    out = tmp_path_factory.mktemp("eval")
    gen.main(["eval", "--out", str(out)])
    return out / "dev"


def test_dev_split_has_ten_sequences_covering_the_mix(dev):
    seqs = sorted(p.name for p in dev.iterdir())
    assert len(seqs) == 10
    tags = {t for s in seqs for t in json.loads((dev / s / "case.json").read_text())["tags"]}
    assert {"clean", "harmless_abbreviations", "missing_document", "missing_field",
            "name_conflict", "address_conflict", "not_resolved", "irrelevant_attachment",
            "injected_instructions"} <= tags


def test_dev_answer_keys_follow_the_rules(dev):
    key = json.loads((dev / "dev03_missing_document" / "answer_key.json").read_text())
    s1, s2 = key["steps"]
    assert s1["checks"]["doc_proof_of_address"] == "issue"
    assert s1["checks"]["address_match"] == "not_applicable"
    assert s2["resolved"] == ["doc_proof_of_address"] and s2["open_issues"] == []

    key = json.loads((dev / "dev04_missing_field" / "answer_key.json").read_text())
    for step in key["steps"]:  # an update cannot fix the form: stays open
        assert step["checks"]["id_number_match"] == "not_applicable"
        assert [i["checklist_item"] for i in step["open_issues"]] == ["field_id_number"]

    key = json.loads((dev / "dev07_dob_conflict_irrelevant_update" / "answer_key.json").read_text())
    assert key["steps"][1]["documents"]["v2_employer_letter.pdf"] == "other"
    assert key["steps"][1]["checks"]["dob_match"] == "issue" and key["steps"][1]["resolved"] == []


def test_evidence_must_come_from_a_current_document():
    seq = gen.dev06_address_not_resolved()
    seq.steps[1].issues[0].evidence[0]["file"] = "v1_photo_id.pdf"  # not a proof of address
    with pytest.raises(ValueError, match="not a current"):
        gen.expected_steps(seq)


def test_not_applicable_item_cannot_be_an_issue():
    seq = gen.dev03_missing_document()
    seq.steps[0].issues = [gen.issue("address_match", "x", ("v1_photo_id.pdf", 1, "Name"))]
    with pytest.raises(ValueError, match="not_applicable"):
        gen.expected_steps(seq)

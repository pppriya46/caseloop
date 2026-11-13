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

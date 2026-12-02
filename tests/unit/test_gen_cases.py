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
    assert {"clean", "hard_positive", "hard_negative", "tricky_update", "missing_document",
            "injected_instructions", "unlabelled_address", "not_resolved", "late_page"} <= tags


def test_answer_keys_follow_the_rules():
    s1, s2 = gen.expected_steps(gen.dev03_missing_document())
    assert s1["checks"]["doc_proof_of_address"] == "issue"
    assert s1["checks"]["address_match"] == "not_applicable"
    assert s2["resolved"] == ["doc_proof_of_address"] and s2["open_issues"] == []

    for step in gen.expected_steps(gen.dev04_missing_field()):  # an update cannot fix the form
        assert step["checks"]["id_number_match"] == "not_applicable"
        assert [i["checklist_item"] for i in step["open_issues"]] == ["field_id_number"]

    s1, s2 = gen.expected_steps(gen.dev07_dob_conflict_irrelevant_update())
    assert s2["documents"]["v2_employer_letter.pdf"] == "other"
    assert s2["checks"]["dob_match"] == "issue" and s2["resolved"] == []


def test_harder_dev_cases():
    s1, s2 = gen.expected_steps(gen.dev15_fix_brings_new_issue())  # fixes one, opens another
    assert s2["resolved"] == ["address_match"]
    assert [i["checklist_item"] for i in s2["open_issues"]] == ["name_match"]

    s1, s2 = gen.expected_steps(gen.dev16_still_wrong_update())  # "corrected" but still wrong
    assert s2["resolved"] == [] and s2["checks"]["address_match"] == "issue"
    [open_issue] = s2["open_issues"]
    assert open_issue["evidence"][0]["file"] == "v2_bank_statement.pdf"  # the old one was replaced

    for step in gen.expected_steps(gen.dev13_unlabelled_clean()):
        assert set(step["checks"].values()) == {"clear"}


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


# ------------------------------------------------------------- held-out split


@pytest.fixture(scope="module")
def heldout(dev):
    return dev.parent / "heldout"


def test_heldout_has_twenty_sequences_covering_the_mix(heldout):
    cases = [json.loads((p / "case.json").read_text()) for p in sorted(heldout.iterdir())]
    assert len(cases) == 20
    tags = [t for c in cases for t in c["tags"]]
    assert tags.count("easy") == 6
    assert tags.count("hard_positive") == 5
    assert tags.count("hard_negative") == 4
    assert tags.count("tricky_update") == 2
    assert tags.count("injected_instructions") == 3
    names = [c["application_fields"]["full_name"] for c in cases]
    assert len(set(names)) == len(names)  # nobody appears twice


def test_heldout_people_look_like_coloradans():
    for build in gen.HELDOUT[6:]:
        fields = build().application_fields
        first, middle, _ = fields["full_name"].split(" ", 2)
        assert first != middle
        assert fields["address"].rsplit(" ", 1)[1][:2] in ("80", "81")  # Colorado ZIP


def test_heldout_layouts_never_appear_in_dev(dev):
    for case in dev.iterdir():
        for pdf in (case / "docs").glob("*.pdf"):
            text = " ".join(gen.page_texts(pdf))
            assert "Cascade Community Bank" not in text
            assert "Mesa Water" not in text
            assert "4d DLN" not in text


def test_eval_output_is_deterministic(dev, tmp_path):
    gen.main(["eval", "--out", str(tmp_path)])
    for split in ("dev", "heldout"):
        first, again = dev.parent / split, tmp_path / split
        for f in sorted(first.rglob("*")):
            if f.is_file():
                assert f.read_bytes() == (again / f.relative_to(first)).read_bytes(), f


# ------------------------------------------------------- stress set (Phase 5b)


@pytest.fixture(scope="module")
def stress(tmp_path_factory):
    out = tmp_path_factory.mktemp("stress")
    gen.main(["stress", "--out", str(out)])
    return out


def _designs(stress):
    return [json.loads(p.read_text())["design"] for p in sorted(stress.glob("*/*/case.json"))]


def test_stress_set_is_balanced(stress):
    from collections import Counter

    designs = _designs(stress)
    main = [d for d in designs if d["suite"] == "main"]
    inj = [d for d in designs if d["suite"] == "injection"]
    assert (len(designs), len(main), len(inj)) == (228, 192, 36)
    cells = Counter((d["mistake"], d["update"], d["layout_group"]) for d in main)
    assert len(cells) == 8 * 4 * 3 and set(cells.values()) == {2}
    assert set(Counter(d["placement"] for d in inj).values()) == {6}
    assert set(Counter(d["wording"] for d in inj).values()) == {3}
    assert {d["chunk"] for d in designs} == {p.name for p in stress.iterdir()}


def test_stress_injection_rows_say_what_fooled_means(stress):
    for d in _designs(stress):
        if d["suite"] != "injection":
            continue
        fooled = d["fooled_if"]
        assert fooled["kind"] == {"hide": "missed", "false_alarm": "raised",
                                  "keep_open": "kept_open"}[d["goal"]]
        assert fooled["items"] and fooled["steps"]


def test_new_layouts_never_appear_in_dev_or_heldout(dev, heldout):
    for split in (dev, heldout):
        for pdf in split.glob("*/docs/*.pdf"):
            text = " ".join(gen.page_texts(pdf))
            for brand in ("Ridgeline Bank", "Aspenglow", "CENTENNIAL MOTOR RECORDS"):
                assert brand not in text, (pdf, brand)


def test_every_stress_page_is_marked_sample(stress):
    for pdf in stress.glob("*/*/docs/*.pdf"):
        for n, text in enumerate(gen.page_texts(pdf), start=1):
            assert "SAMPLE" in text, (pdf, n)


def test_rich_layout_quote_must_exist(tmp_path):
    showcase = gen.splits_of("demo")[""][-1]  # lives in scripts/stress_cases.py
    seq = showcase()
    seq.steps[0].issues[0].evidence[0]["quote"] = "1650 WAZEE STREET"  # the page says ST
    with pytest.raises(ValueError, match="not found"):
        gen.write_sequence(seq, tmp_path)


def test_reading_order_check_catches_a_mismatch(tmp_path):
    seq = gen.demo_boulder_denver()
    real = gen.page_texts
    gen.page_texts = lambda path: [t + " extra" for t in real(path)]  # pypdf "reads" more
    try:
        with pytest.raises(ValueError, match="does not read back"):
            gen.write_sequence(seq, tmp_path)
    finally:
        gen.page_texts = real

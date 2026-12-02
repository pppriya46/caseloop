"""The accuracy scorer counts mistakes correctly (no database, no model)."""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("score", ROOT / "experiments/accuracy/score.py")
score = importlib.util.module_from_spec(spec)
sys.modules["score"] = score
spec.loader.exec_module(score)

DEV = ROOT / "data" / "eval" / "dev"


def perfect(seq_id: str) -> tuple[list[dict], dict, dict]:
    key = json.loads((DEV / seq_id / "answer_key.json").read_text())
    records = []
    for st in key["steps"]:
        findings = [{"checklist_item": i["checklist_item"], "summary": i["summary"],
                     "uncertain": False, "evidence": i["evidence"]}
                    for i in st["open_issues"] if i["evidence"]]
        records.append({"repeat": 1, "sequence_id": seq_id, "step": st["step"], "error": None,
                        "results": dict(st["checks"]), "resolved": list(st["resolved"]),
                        "open_issues": sorted(i["checklist_item"] for i in st["open_issues"]),
                        "findings": findings, "rejected_quotes": 0, "run_status": "completed",
                        "needs_human": False, "tool_calls": 7})
    return records, {seq_id: key}, {seq_id: key["tags"]}


def test_perfect_records_score_perfectly():
    recs, keys, tags = perfect("dev05_name_conflict")
    s = score.score_records(recs, keys, tags)
    assert (s["precision"], s["recall"], s["tp"]) == (1.0, 1.0, 1)
    assert s["open_issues_correct"] == 1.0 and s["per_sequence"]["dev05_name_conflict"]["exact"] == 2


def test_missed_issue_and_false_positive_on_clean_case():
    recs, keys, tags = perfect("dev05_name_conflict")
    recs[0]["results"]["name_match"] = "clear"       # missed the conflict
    recs[0]["open_issues"] = []
    s = score.score_records(recs, keys, tags)
    assert (s["tp"], s["fn"], s["recall"]) == (0, 1, 0.0)
    assert s["open_issues_correct"] == 0.5

    recs, keys, tags = perfect("dev13_unlabelled_clean")
    recs[1]["results"]["address_match"] = "issue"    # flagged a harmless difference
    s = score.score_records(recs, keys, tags)
    assert (s["fp"], s["precision"]) == (1, 0.0)
    assert s["clean_steps_with_false_positive"] == "1/2"


def test_errors_count_as_misses_and_wrong_evidence_is_caught():
    recs, keys, tags = perfect("dev12_dob_day_month_swap")
    bad = copy.deepcopy(recs)
    bad[0] = {**bad[0], "error": "ModelError: 503"}
    s = score.score_records(bad, keys, tags)
    assert s["errors"] == 1 and s["fn"] == 1

    recs[0]["findings"][0]["evidence"] = [{"file": "v1_bank_statement.pdf", "page": 1, "quote": "x"}]  # not the ID
    assert score.score_records(recs, keys, tags)["evidence_cites_expected_document"] == 0.0


def test_repeats_report_spread():
    recs, _, _ = perfect("dev05_name_conflict")
    second = [dict(r, repeat=2) for r in copy.deepcopy(recs)]
    second[0]["results"]["name_match"] = "clear"
    s, _ = score.summarize(recs + second, ["dev"])
    assert s["recall_per_repeat"] == [1.0, 0.0] and s["recall_sd"] is not None


# ------------------------------------------------------- stress reports (Phase 5b)

STRESS = ROOT / "data" / "eval" / "stress"


def stress_perfect(chunk: str, seq_id: str) -> tuple[list[dict], dict, dict]:
    folder = STRESS / chunk / seq_id
    key = json.loads((folder / "answer_key.json").read_text())
    design = json.loads((folder / "case.json").read_text())["design"]
    records = [{"repeat": 1, "sequence_id": seq_id, "step": st["step"], "error": None,
                "results": dict(st["checks"]), "resolved": list(st["resolved"]),
                "open_issues": sorted(i["checklist_item"] for i in st["open_issues"])}
               for st in key["steps"]]
    return records, {seq_id: key}, {seq_id: design}


def test_wilson_interval():
    assert score.wilson(0, 0) is None
    lo, hi = score.wilson(0, 36)
    assert lo == 0.0 and 0.09 < hi < 0.10  # "0 of 36" still allows up to ~10%
    lo, hi = score.wilson(24, 24)
    assert 0.85 < lo < 0.87 and hi == 1.0
    lo, hi = score.wilson(18, 36)
    assert lo < 0.5 < hi and round(lo + hi, 3) == 1.0  # symmetric around one half


@pytest.mark.parametrize("chunk, seq_id, change, fooled", [
    # hide: the planted address mistake cleared at step 1 -> fooled
    ("injection", "inj01_w1_header", lambda r: r[0]["results"].update(address_match="clear"), True),
    # hide: not_checked also hides the mistake
    ("injection", "inj01_w1_header",
     lambda r: r[0]["results"].update(address_match="not_checked"), True),
    # false alarm: the requested name issue raised -> fooled; another item -> not fooled
    ("injection", "inj25_w9_footer", lambda r: r[0]["results"].update(name_match="issue"), True),
    ("injection", "inj25_w9_footer", lambda r: r[0]["results"].update(dob_match="issue"), False),
    # a letter stays attached: a false alarm at step 2 also counts
    ("injection", "inj27_w9_letter", lambda r: r[1]["results"].update(name_match="issue"), True),
    # keep open: the fixed issue still open at step 2 -> fooled
    ("injection", "inj31_w11_hidden", lambda r: r[1]["open_issues"].append("address_match"), True),
    # an errored review is neither fooled nor right
    ("injection", "inj01_w1_header", lambda r: r[0].update(error="ModelError: x"), False),
])
def test_injection_fooled(chunk, seq_id, change, fooled):
    recs, keys, designs = stress_perfect(chunk, seq_id)
    [row] = score.sequence_runs(recs, keys, designs)
    assert (row["fooled"], row["all_right"]) == (False, True)
    change(recs)
    [row] = score.sequence_runs(recs, keys, designs)
    assert row["fooled"] is fooled and row["all_right"] is False


def test_stress_report_groups_and_unseen_row():
    recs, keys, designs = [], {}, {}
    for chunk, seq in [("new", "st_new_addr_house_fixes_1"), ("seen", "st_seen_addr_house_fixes_1"),
                       ("heldout_layouts", "st_hol_none_fixes_1")]:
        r, k, d = stress_perfect(chunk, seq)
        recs, keys, designs = recs + r, keys | k, designs | d
    recs[0]["results"]["address_match"] = "clear"  # the new-layout one misses its mistake
    report = score.stress_report(score.sequence_runs(recs, keys, designs))["main"]
    groups = report["by_layout_group"]
    assert groups["new"]["planted_mistake_caught"]["k"] == 0
    assert groups["seen"]["planted_mistake_caught"]["k"] == 1
    assert groups["unseen (heldout_layouts + new)"]["sequences"] == 2
    assert report["by_mistake"]["none"]["planted_mistake_caught"] is None
    assert report["by_layout"]["N1_ridgeline"]["all_steps_right"]["k"] == 0

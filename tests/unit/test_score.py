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
    s = score.summarize(recs + second, "dev")
    assert s["recall_per_repeat"] == [1.0, 0.0] and s["recall_sd"] is not None

"""Draw the sample for the manual evidence check (PLAN.md, Phase 5: "does the quote
support the claim?"). The automatic check only proves a quote exists on the cited page;
a person judges whether it actually supports what the AI said.

    uv run python experiments/accuracy/evidence_sample.py

Writes experiments/accuracy/evidence_check_sample.csv: 24 AI findings from the frozen
Gemini runs (held-out, stress new layouts, stress injection), 6 per check and 2 per run
within each check, at most one per case, drawn with a fixed seed. Fill in "supports_claim" (yes / partly / no)
and, if not yes, a short note. Re-running gives the same sample.
"""

from __future__ import annotations

import csv
import json
import random
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RAW = REPO / "experiments" / "results" / "raw"
RUNS = {  # the frozen gemini-3.8-flash runs (prompt e37b4cdb0c7b9dec)
    "heldout": ("20261130T150919Z_heldout_models-gemini-3.8-flash.json", "heldout"),
    "stress-new": ("20261202T082422Z_stress-new_models-gemini-3.8-flash.json", "stress/new"),
    "stress-injection": ("20261202T194306Z_stress-injection_models-gemini-3.8-flash.json",
                         "stress/injection"),
}
CHECKS = {"name_match": "full_name", "dob_match": "date_of_birth", "address_match": "address",
          "id_number_match": "id_number"}
PER_CHECK_PER_RUN = 2
SEED = 20261202
OUT = REPO / "experiments" / "accuracy" / "evidence_check_sample.csv"
DOC = {"photo_id": "photo ID", "bank_statement": "bank statement", "utility_bill": "utility bill"}


def doc_name(file: str) -> str:
    stem = file.removesuffix(".pdf").split("_", 1)[-1]
    return DOC.get(stem, stem.replace("_", " "))


def main() -> None:
    rng = random.Random(SEED)
    rows = []
    for run, (raw_file, split) in RUNS.items():
        records = json.loads((RAW / raw_file).read_text())["records"]
        if run == "heldout":
            records = [r for r in records if r["repeat"] == 1]  # 3 repeats of the same cases
        found = [(r, f) for r in records if not r["error"] for f in r["findings"]
                 if f["checklist_item"] in CHECKS]
        for check in CHECKS:
            pool, seen = [], set()
            for x in found:  # one finding per case: both steps often repeat the same evidence
                if x[1]["checklist_item"] == check and x[0]["sequence_id"] not in seen:
                    seen.add(x[0]["sequence_id"])
                    pool.append(x)
            for rec, finding in rng.sample(pool, min(PER_CHECK_PER_RUN, len(pool))):
                folder = next((REPO / "data" / "eval" / split).glob(f"**/{rec['sequence_id']}"))
                form = json.loads((folder / "case.json").read_text())["application_fields"]
                rows.append({
                    "check": check.removesuffix("_match").replace("_", " "),
                    "run": run, "sequence": rec["sequence_id"], "step": rec["step"],
                    "form_says": form.get(CHECKS[check], ""),
                    "ai_claim": finding["summary"],
                    "quoted_evidence": " | ".join(
                        f"{doc_name(e['file'])} p.{e['page']}: \"{' / '.join(e['quote'].splitlines())}\""
                        for e in finding["evidence"]),
                    "supports_claim": "", "note": "",
                })
    order = list(CHECKS)
    rows.sort(key=lambda r: (order.index(r["check"].replace(" ", "_") + "_match"), r["run"]))
    with OUT.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["no", *rows[0]])
        w.writeheader()
        for n, row in enumerate(rows, start=1):
            w.writerow({"no": n, **row})
    print(f"{len(rows)} findings -> {OUT.relative_to(REPO)}")


if __name__ == "__main__":
    main()

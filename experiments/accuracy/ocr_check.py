"""How well does OCR read the scanned test documents (data/eval/scans/)? No model, no cost.

    uv run python experiments/accuracy/ocr_check.py      # needs tesseract

Compares the OCR text of every scan with the text of the original PDF, and checks whether
the key evidence (the exact words a correct finding must quote) survived the scan.
"""

from __future__ import annotations

import difflib
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from caseloop.domain.documents.extract import extract_pages
from caseloop.domain.documents.ocr import available
from caseloop.domain.review.issues import normalize_ws, quote_on_page

REPO = Path(__file__).resolve().parents[2]


def main() -> int:
    if not available():
        print("tesseract is not installed (brew install tesseract)")
        return 2
    similar, seconds, misses, quotes_ok, quotes, pages, unread = [], [], [], 0, 0, 0, 0
    for folder in sorted((REPO / "data" / "eval" / "scans").iterdir()):
        case = json.loads((folder / "case.json").read_text())
        key = json.loads((folder / "answer_key.json").read_text())
        original = REPO / case["scanned_from"]
        text: dict[str, list[dict]] = {}
        for u in (u for s in case["steps"] for u in s["uploads"]):
            t = time.perf_counter()
            got = extract_pages((folder / u["file"]).read_bytes()).pages
            seconds.append(time.perf_counter() - t)
            want = extract_pages((original / u["file"]).read_bytes()).pages
            text[Path(u["file"]).name] = got
            for g, w in zip(got, want, strict=True):
                pages += 1
                unread += not g["text"]
                similar.append(difflib.SequenceMatcher(None, normalize_ws(g["text"]),
                                                       normalize_ws(w["text"]), autojunk=False).ratio())
        seen = set()
        for step in key["steps"]:
            for e in (e for i in step["open_issues"] for e in i["evidence"]):
                k = (e["file"], e["page"], e["quote"])
                if k in seen:
                    continue
                seen.add(k)
                quotes += 1
                ok = quote_on_page(e["quote"], text[e["file"]][e["page"] - 1]["text"], ocr=True)
                quotes_ok += ok
                if not ok:
                    misses.append({"sequence": case["sequence_id"], "file": e["file"], "quote": e["quote"]})
    report = {"pages": pages, "pages_without_text": unread,
              "text_similarity_avg": round(sum(similar) / len(similar), 4),
              "text_similarity_worst_page": round(min(similar), 4),
              "key_evidence_readable": f"{quotes_ok}/{quotes}", "misses": misses,
              "seconds_per_document_avg": round(sum(seconds) / len(seconds), 2)}
    print(json.dumps(report, indent=2))
    out = REPO / "experiments" / "results" / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}_ocr_check.json"
    out.write_text(json.dumps(report, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

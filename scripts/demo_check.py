"""Run the Boulder/Denver demo end to end through the API and check each step.

    uv run python scripts/demo_check.py                       # local stack (API on :8000)
    uv run python scripts/demo_check.py --api http://localhost:9080/api --label gcp-vm

Uses whatever model the stack runs (fake or Gemini). Talks to the API only, so it
also works through the SSH tunnel to the VM. Steps (PLAN.md "Done means" 1):
  1. upload the photo ID and the Denver bank statement -> the address conflict is flagged
  2. approve the proposed task twice at the same moment  -> exactly one task is created
  3. upload the corrected statement                       -> the issue is marked resolved
  4. the timeline shows the whole story
Results: experiments/results/<time>_demo_check_<label>.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "data" / "demo" / "boulder_denver"
RESULTS = ROOT / "experiments" / "results"
V1 = [("photo_id", DEMO / "docs" / "v1_photo_id.pdf"), ("bank_statement", DEMO / "docs" / "v1_bank_statement.pdf")]
V2 = [("bank_statement", DEMO / "docs" / "v2_bank_statement_corrected.pdf")]


def files(uploads):
    return [("files", (p.name, p.read_bytes(), "application/pdf")) for _, p in uploads]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--api", default=os.environ.get("CASELOOP_API", "http://localhost:8000"))
    ap.add_argument("--email", default=os.environ.get("CASELOOP_EMAIL", "demo@caseloop.dev"))
    ap.add_argument("--password", default=os.environ.get("CASELOOP_PASSWORD", "caseloop-demo-2026"))
    ap.add_argument("--label", default="local", help="where it ran, used in the results file name")
    ap.add_argument("--timeout", type=float, default=300, help="seconds to wait for each review")
    args = ap.parse_args()

    http = httpx.Client(base_url=args.api.rstrip("/"), timeout=60)
    r = http.post("/auth/login", json={"email": args.email, "password": args.password})
    r.raise_for_status()
    auth = {"Authorization": f"Bearer {r.json()['token']}"}
    checks: list[dict] = []
    facts: dict = {}

    def check(name: str, ok: bool, detail=None) -> bool:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail is not None else ""))
        return bool(ok)

    def wait_review(case_id: str, version: int) -> dict:
        start = time.monotonic()
        while time.monotonic() - start < args.timeout:
            d = http.get(f"/cases/{case_id}", headers=auth).json()
            job = d.get("latest_job") or {}
            if job.get("case_version") == version and job.get("status") in ("published", "dead", "outdated"):
                facts[f"review_v{version}_seconds"] = round(time.monotonic() - start, 1)
                facts[f"review_v{version}_model"] = (d.get("review") or {}).get("model_id")
                return d
            time.sleep(2)
        raise TimeoutError(f"review of version {version} not finished after {args.timeout:g}s")

    def address_issue(d: dict) -> dict | None:
        return next((i for i in d["issues"] if i["field"] == "address"), None)

    print("1. Upload photo ID + Denver bank statement")
    fields = json.loads((DEMO / "case.json").read_text())["application_fields"]
    r = http.post("/cases", headers=auth, files=files(V1),
                  data={"application_fields": json.dumps(fields), "doc_types": [t for t, _ in V1]})
    r.raise_for_status()
    case_id = r.json()["case_id"]
    facts["case_id"] = case_id
    d = wait_review(case_id, 1)
    check("review of version 1 published", d["latest_job"]["status"] == "published", d["latest_job"]["status"])
    issue = address_issue(d)
    check("the address conflict is flagged", issue is not None and issue["status"] == "open",
          issue and issue["summary"])
    if issue:
        facts["evidence"] = [f"{e['doc_type']} p{e['page']}: {e['quote']}" for e in issue["evidence"]]
    tasks = [t for t in d["tasks"] if t["approvable"]]
    check("a task is proposed for the reviewer", bool(tasks), tasks and tasks[0]["text"])

    if tasks:
        print("2. Approve the task twice at the same moment")
        task_id, responses, barrier = tasks[0]["id"], [], threading.Barrier(2)

        def approve() -> None:
            with httpx.Client(base_url=http.base_url, timeout=60) as h:
                barrier.wait()
                responses.append(h.post(f"/tasks/{task_id}/approve", headers=auth))

        threads = [threading.Thread(target=approve) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        codes = sorted(x.status_code for x in responses)
        created = sorted(x.json().get("created") for x in responses if x.status_code == 200)
        check("both clicks answered OK, only one created a task",
              codes == [200, 200] and created == [False, True], {"codes": codes, "created": created})

    print("3. Upload the corrected bank statement")
    r = http.post(f"/cases/{case_id}/documents", headers=auth, files=files(V2),
                  data={"doc_types": [t for t, _ in V2]})
    r.raise_for_status()
    d = wait_review(case_id, 2)
    check("review of version 2 published", d["latest_job"]["status"] == "published", d["latest_job"]["status"])
    issue = address_issue(d)
    check("the address issue is resolved in version 2",
          issue is not None and issue["status"] == "resolved" and issue["resolved_in_version"] == 2,
          issue and {"status": issue["status"], "resolved_in_version": issue["resolved_in_version"]})

    print("4. Timeline")
    events = http.get(f"/cases/{case_id}/timeline", headers=auth).json()
    facts["timeline"] = [f"v{e['case_version']} {e['event_type']}" for e in events]
    for line in facts["timeline"]:
        print("    " + line)
    check("the timeline records the resolution", any("resolv" in e["event_type"] for e in events))

    passed = all(c["ok"] for c in checks)
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = RESULTS / f"{stamp}_demo_check_{args.label}.json"
    out.write_text(json.dumps({"label": args.label, "api": args.api, "passed": passed,
                               "checks": checks, "facts": facts}, indent=2, default=str))
    print(f"\n{'ALL PASS' if passed else 'SOME CHECKS FAILED'}  ->  {out.relative_to(ROOT)}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())

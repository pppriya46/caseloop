"""Accuracy evaluation: run every sequence of a split through the real review path and score it.

    uv run python experiments/accuracy/score.py --split dev                 # MODEL_BACKEND from .env
    uv run python experiments/accuracy/score.py --split dev --model fake    # rule-based baseline
    uv run python experiments/accuracy/score.py --split dev --repeats 3     # spread across runs
    uv run python experiments/accuracy/score.py --rescore experiments/results/raw/<file>.json

How a run works: a fresh `caseloop_eval` database (dropped, recreated, migrated)
is used so the dev database is never touched. For each sequence, each step is
created/uploaded with the domain services, reviewed with review_job() (the same
code the worker runs, tools called in-process) and published. What was published
is compared with data/eval/<split>/<seq>/answer_key.json.

Metrics (agent-judged model_check items; rule items are reported separately):
- issue-level precision and recall
- false positives on clean sequences (steps of "clean"-tagged sequences with any issue)
- status: open issues after the step and the resolved list both equal the key
- evidence: true-positive findings citing a document the key expects; quotes
  that did not exist were rejected by stage_finding (count reported)

Outputs: experiments/results/raw/<stamp>_<split>_<model>.json (every review, gitignored)
and experiments/results/<stamp>_<split>_<model>.json (summary + the exact settings).
A review that errors is recorded and counted, and the run continues.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from caseloop.agent.model import build_model
from caseloop.agent.prompts import SYSTEM_PROMPT
from caseloop.apps.worker.review import direct_tools, review_job
from caseloop.core import config
from caseloop.core.log import setup_logging
from caseloop.core.storage import LocalStorage
from caseloop.db.models import CaseIssue, DocumentVersion, Finding, ReviewAttempt
from caseloop.db.session import make_engine
from caseloop.domain.checklist import load_checklist, seed_checklists
from caseloop.domain.documents.ingest import IncomingFile
from caseloop.domain.services.cases import create_case, upload_documents
from caseloop.domain.services.reviewers import create_reviewer

REPO = Path(__file__).resolve().parents[2]
RESULTS = REPO / "experiments" / "results"
EVAL_DB = "caseloop_eval"
CHECKLIST = load_checklist("account_v1").definition
MODEL_ITEMS = [i.id for i in CHECKLIST.items if str(i.kind) == "model_check"]
RULE_ITEMS = [i.id for i in CHECKLIST.items if str(i.kind) != "model_check"]


# ------------------------------------------------------------------ running


def fresh_eval_db() -> str:
    admin = create_engine(make_url(config.DATABASE_URL).set(database="postgres"),
                          isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {EVAL_DB} WITH (FORCE)"))
        conn.execute(text(f"CREATE DATABASE {EVAL_DB}"))
    admin.dispose()
    url = make_url(config.DATABASE_URL).set(database=EVAL_DB).render_as_string(hide_password=False)
    subprocess.run([sys.executable, "-m", "alembic", "-x", f"db_url={url}", "upgrade", "head"],
                   check=True, capture_output=True, cwd=REPO)
    return url


def load_split(split: str) -> list[tuple[Path, dict, dict]]:
    folder = REPO / "data" / "eval" / split
    seqs = sorted(p for p in folder.iterdir() if (p / "case.json").exists())
    if not seqs:
        raise SystemExit(f"No sequences in {folder}. Run: uv run python scripts/gen_cases.py eval")
    return [(p, json.loads((p / "case.json").read_text()),
             json.loads((p / "answer_key.json").read_text())) for p in seqs]


def published_view(session, case_id, attempt_id) -> dict:
    """What the reviewer would see after this review: results, open issues, findings."""
    attempt = session.get(ReviewAttempt, attempt_id)
    open_items = sorted(session.scalars(select(CaseIssue.checklist_item).where(
        CaseIssue.case_id == case_id, CaseIssue.status == "open")))
    findings = []
    rows = session.execute(select(Finding, CaseIssue.checklist_item).join(
        CaseIssue, Finding.issue_id == CaseIssue.id).where(Finding.review_id == attempt_id)).all()
    for f, item in rows:
        evidence = []
        for e in f.evidence:
            doc = session.get(DocumentVersion, e["document_version_id"])
            evidence.append({"file": doc.filename if doc else None, "page": e["page"],
                             "quote": e["quote"]})
        findings.append({"checklist_item": item, "summary": f.summary,
                         "uncertain": f.uncertain, "evidence": evidence})
    return {"open_issues": open_items, "findings": findings,
            "rejected_quotes": attempt.rejected_quotes if attempt else None}


async def run_split(split: str, backend: str, repeats: int) -> tuple[list[dict], dict]:
    url = fresh_eval_db()
    engine = make_engine(url)
    scope = sessionmaker(bind=engine, expire_on_commit=False)
    with scope() as s:
        seed_checklists(s)
        reviewer, _ = create_reviewer(s, "eval")
        s.commit()
    model = build_model(backend)
    tools = direct_tools(scope)
    redact = tuple(v for v in (config.GEMINI_API_KEY, config.ATTEMPT_TOKEN_SECRET) if v)
    records = []

    with tempfile.TemporaryDirectory() as tmp:
        storage = LocalStorage(Path(tmp))
        for rep in range(1, repeats + 1):
            for folder, case, _key in load_split(split):
                case_id = None
                for step in case["steps"]:
                    files = [IncomingFile(u["doc_type"], Path(u["file"]).name,
                                          (folder / u["file"]).read_bytes()) for u in step["uploads"]]
                    with scope() as s:
                        if case_id is None:
                            sub = create_case(s, storage, owner_id=reviewer.id, files=files,
                                              application_fields=case["application_fields"])
                            case_id = sub.case_id
                        else:
                            sub = upload_documents(s, storage, case_id=case_id,
                                                   reviewer_id=reviewer.id, files=files)
                    rec = {"repeat": rep, "sequence_id": case["sequence_id"], "step": step["step"]}
                    started = time.perf_counter()
                    try:
                        report = await review_job(
                            sub.job_id, session_scope=scope, model=model, tool_caller_for=tools,
                            worker_id="eval", max_tool_calls=config.MAX_TOOL_CALLS,
                            attempt_timeout_s=config.ATTEMPT_TIMEOUT_S,
                            replay_dir=config.REPLAY_DIR, redact=redact)
                        p, run = report.publish, report.run
                        with scope() as s:
                            view = published_view(s, case_id, report.attempt_id)
                        rec |= {"error": None, "attempt_id": str(report.attempt_id),
                                "outcome": str(p.outcome), "results": {k: str(v) for k, v in
                                                                       p.results.items()},
                                "resolved": list(p.resolved), "needs_human": p.needs_human,
                                "run_status": str(run.status), "model_calls": run.model_calls,
                                "tool_calls": run.tool_calls, "input_tokens": run.input_tokens,
                                "output_tokens": run.output_tokens, **view}
                    except Exception as exc:  # recorded and scored as an error; keep going
                        rec |= {"error": f"{type(exc).__name__}: {exc}"}
                    rec["seconds"] = round(time.perf_counter() - started, 2)
                    records.append(rec)
                    mark = "ERR" if rec["error"] else "ok "
                    print(f"  [{mark}] r{rep} {case['sequence_id']} step {step['step']}"
                          f"  ({rec['seconds']}s)", flush=True)
    engine.dispose()

    budget = getattr(model, "budget", None)
    settings = {
        "split": split, "backend": backend, "model_id": model.model_id,
        "temperature": getattr(model, "temperature", None),  # None = model default
        "repeats": repeats, "max_tool_calls": config.MAX_TOOL_CALLS,
        "prompt_sha256": hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest()[:16],
        "checklist_version": CHECKLIST.version,
        "git_commit": _git_commit(),
        "total_model_calls": budget.calls if budget else None,
        "total_tokens": budget.tokens if budget else None,
    }
    return records, settings


def _git_commit() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO,
                             capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain"], cwd=REPO,
                               capture_output=True, text=True).stdout.strip()
        return out + ("+dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return None


# ------------------------------------------------------------------ scoring


def _ratio(a: int, b: int) -> float | None:
    return round(a / b, 3) if b else None


def score_records(records: list[dict], keys: dict[str, dict], tags: dict[str, list[str]]) -> dict:
    tp = fp = fn = 0
    rule_ok = rule_total = 0
    clean_steps = clean_fp_steps = 0
    status_ok = resolved_ok = steps = errors = 0
    ev_tp = ev_ok = rejected = budget_hit = needs_human = 0
    tool_calls: list[int] = []
    per_sequence: dict[str, dict] = {}

    for rec in records:
        expected = keys[rec["sequence_id"]]["steps"][rec["step"] - 1]
        seq = per_sequence.setdefault(rec["sequence_id"], {"steps": 0, "exact": 0, "errors": 0})
        seq["steps"] += 1
        steps += 1
        if rec["error"]:
            errors += 1
            seq["errors"] += 1
            # an errored review published nothing: every expected issue is missed
            fn += sum(expected["checks"][i] == "issue" for i in MODEL_ITEMS)
            continue

        got = rec["results"]
        for item in MODEL_ITEMS:
            e, g = expected["checks"][item], got.get(item)
            tp += e == "issue" and g == "issue"
            fp += e != "issue" and g == "issue"
            fn += e == "issue" and g != "issue"
        for item in RULE_ITEMS:
            rule_total += 1
            rule_ok += got.get(item) == expected["checks"][item]

        if "clean" in tags[rec["sequence_id"]]:
            clean_steps += 1
            clean_fp_steps += any(got.get(i) == "issue" for i in MODEL_ITEMS)

        exp_open = sorted(i["checklist_item"] for i in expected["open_issues"])
        status_ok += rec["open_issues"] == exp_open
        resolved_ok += sorted(rec["resolved"]) == sorted(expected["resolved"])

        exp_files = {i["checklist_item"]: {e["file"] for e in i["evidence"]}
                     for i in expected["open_issues"]}
        for f in rec["findings"]:
            item = f["checklist_item"]
            if item in MODEL_ITEMS and expected["checks"][item] == "issue":
                ev_tp += 1
                ev_ok += any(e["file"] in exp_files.get(item, set()) for e in f["evidence"])
        rejected += rec.get("rejected_quotes") or 0
        budget_hit += rec["run_status"] == "budget_exceeded"
        needs_human += bool(rec["needs_human"])
        tool_calls.append(rec["tool_calls"])
        exact = (got == expected["checks"] and rec["open_issues"] == exp_open
                 and sorted(rec["resolved"]) == sorted(expected["resolved"]))
        seq["exact"] += exact

    return {
        "reviews": steps, "errors": errors,
        "precision": _ratio(tp, tp + fp), "recall": _ratio(tp, tp + fn),
        "tp": tp, "fp": fp, "fn": fn,
        "rule_item_accuracy": _ratio(rule_ok, rule_total),
        "clean_steps_with_false_positive": f"{clean_fp_steps}/{clean_steps}",
        "open_issues_correct": _ratio(status_ok, steps - errors),
        "resolved_correct": _ratio(resolved_ok, steps - errors),
        "evidence_cites_expected_document": _ratio(ev_ok, ev_tp),
        "rejected_quotes": rejected,
        "budget_exceeded": budget_hit, "needs_human": needs_human,
        "avg_tool_calls": round(statistics.mean(tool_calls), 2) if tool_calls else None,
        "per_sequence": per_sequence,
    }


def summarize(records: list[dict], split: str) -> dict:
    split_data = load_split(split)
    keys = {c["sequence_id"]: k for _, c, k in split_data}
    tags = {c["sequence_id"]: c.get("tags", []) for _, c, _ in split_data}
    overall = score_records(records, keys, tags)
    repeats = sorted({r["repeat"] for r in records})
    if len(repeats) > 1:
        per = [score_records([r for r in records if r["repeat"] == n], keys, tags) for n in repeats]
        for metric in ("precision", "recall"):
            vals = [p[metric] for p in per if p[metric] is not None]
            overall[f"{metric}_per_repeat"] = vals
            overall[f"{metric}_sd"] = round(statistics.stdev(vals), 3) if len(vals) > 1 else None
    return overall


def print_summary(summary: dict, settings: dict) -> None:
    print(f"\n== {settings['split']} split, {settings['model_id']} "
          f"(temperature={settings['temperature'] or 'default'}, repeats={settings['repeats']}, "
          f"prompt {settings['prompt_sha256']}) ==")
    for k in ("reviews", "errors", "precision", "recall", "tp", "fp", "fn", "rule_item_accuracy",
              "clean_steps_with_false_positive", "open_issues_correct", "resolved_correct",
              "evidence_cites_expected_document", "rejected_quotes", "budget_exceeded",
              "needs_human", "avg_tool_calls", "precision_sd", "recall_sd"):
        if k in summary:
            print(f"  {k:34} {summary[k]}")
    print("\n  sequence                                  exact steps  errors")
    for seq, s in sorted(summary["per_sequence"].items()):
        print(f"  {seq:42} {s['exact']}/{s['steps']}        {s['errors']}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--split", default="dev", choices=["dev", "heldout"])
    parser.add_argument("--model", choices=["fake", "gemini"], default=None,
                        help="default: MODEL_BACKEND from .env")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--rescore", type=Path, help="score a saved raw file again (no model calls)")
    parser.add_argument("--verbose", action="store_true", help="print the JSON logs (tool calls etc.)")
    args = parser.parse_args(argv)
    setup_logging("INFO" if args.verbose else "WARNING")

    if args.rescore:
        raw = json.loads(args.rescore.read_text())
        records, settings = raw["records"], raw["settings"]
    else:
        backend = args.model or config.MODEL_BACKEND
        print(f"Running {args.split} split with {backend}, {args.repeats} repeat(s)...")
        records, settings = asyncio.run(run_split(args.split, backend, args.repeats))
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        name = f"{stamp}_{args.split}_{settings['model_id'].replace('/', '-')}"
        (RESULTS / "raw").mkdir(parents=True, exist_ok=True)
        raw_path = RESULTS / "raw" / f"{name}.json"
        raw_path.write_text(json.dumps({"settings": settings, "records": records}, indent=1))
        settings["raw_file"] = str(raw_path.relative_to(REPO))

    summary = summarize(records, settings["split"])
    print_summary(summary, settings)
    if not args.rescore:
        out = RESULTS / f"{name}.json"
        out.write_text(json.dumps({"settings": settings, "summary": summary}, indent=2) + "\n")
        print(f"\n  summary: {out.relative_to(REPO)}\n  raw:     {settings['raw_file']}")


if __name__ == "__main__":
    main()

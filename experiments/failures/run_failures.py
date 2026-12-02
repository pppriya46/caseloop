"""Phase 4 failure tests against the running Docker stack (PLAN.md, "Tests and failure injection").

    uv run python experiments/failures/run_failures.py            # all 12 tests
    uv run python experiments/failures/run_failures.py s2 i1      # only some
    uv run python experiments/failures/run_failures.py --list

Needs the stack up with the fake model:
    docker compose -f docker-compose.yml -f deploy/compose.fake.yml up -d --build

The script stops and starts services itself (the worker, the relay, RabbitMQ,
Postgres, the API) and puts everything back at the end. Special workers (a slow
fake model, a crash point, an unreachable model) run as throwaway containers
started with `docker compose run`, which never restart by themselves.

Every test ends with the invariant checker, scoped to the cases that test
created. Results: experiments/results/<time>_failures.json.

Settings (environment): CASELOOP_API (default http://localhost:8000),
CASELOOP_EMAIL / CASELOOP_PASSWORD (default: the local demo reviewer),
FAILURE_COMPOSE_FILES (default "docker-compose.yml,deploy/compose.fake.yml").
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import threading
import time
import traceback
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select

from caseloop.core import config
from caseloop.db.models import ApprovedTask, Case, OutboxEvent, ReviewAttempt, ReviewJob, TaskProposal
from caseloop.db.session import SessionLocal
from caseloop.domain.invariants import check_invariants, in_progress

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "experiments" / "results"
DEMO = ROOT / "data" / "demo" / "boulder_denver"
HELDOUT = ROOT / "data" / "eval" / "heldout"

API = os.environ.get("CASELOOP_API", "http://localhost:8000")
EMAIL = os.environ.get("CASELOOP_EMAIL", "demo@caseloop.dev")
PASSWORD = os.environ.get("CASELOOP_PASSWORD", "caseloop-demo-2026")
COMPOSE = ["docker", "compose"] + [
    a for f in os.environ.get("FAILURE_COMPOSE_FILES", "docker-compose.yml,deploy/compose.fake.yml").split(",")
    for a in ("-f", f)]

SLOW = {"FAKE_LATENCY_S": "1.5"}  # a fake review then takes ~15 s: time to break things mid-review
UNREACHABLE_MODEL = {  # the real Gemini client, pointed at a closed port; a fake key, so nothing can cost money
    "MODEL_BACKEND": "gemini", "GEMINI_API_KEY": "not-a-real-key",
    "GEMINI_BASE_URL": "http://127.0.0.1:9", "GEMINI_MODEL": config.GEMINI_MODEL or "models/gemini-3.8-flash",
}


# ------------------------------------------------------------------ docker


def sh(args: list[str], check: bool = True, timeout: float = 180) -> str:
    p = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(args)} failed: {p.stderr.strip()[-500:]}")
    return (p.stdout + p.stderr).strip()


def compose(*args: str, check: bool = True) -> str:
    return sh(COMPOSE + list(args), check=check)


def container_of(service: str) -> str:
    return compose("ps", "-a", "-q", service).splitlines()[0]


def wait_healthy(service: str, timeout: float = 120) -> None:
    cid = container_of(service)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if sh(["docker", "inspect", "-f", "{{.State.Health.Status}}", cid], check=False) == "healthy":
            return
        time.sleep(1)
    raise RuntimeError(f"{service} not healthy after {timeout:g}s")


@dataclass
class Containers:
    """Throwaway containers started by one test; removed at the end."""
    names: list[str] = field(default_factory=list)

    def run(self, service: str, label: str, env: dict[str, str] | None = None) -> str:
        name = f"caseloop-ft-{label}-{uuid.uuid4().hex[:6]}"
        args = ["run", "-d", "--no-deps", "--name", name]
        for k, v in (env or {}).items():
            args += ["-e", f"{k}={v}"]
        compose(*args, service)
        self.names.append(name)
        return name

    @staticmethod
    def state(name: str) -> tuple[str, int]:
        out = sh(["docker", "inspect", "-f", "{{.State.Status}} {{.State.ExitCode}}", name])
        status, code = out.split()
        return status, int(code)

    def wait_exit(self, name: str, timeout: float = 60) -> int | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status, code = self.state(name)
            if status == "exited":
                return code
            time.sleep(0.5)
        return None

    @staticmethod
    def logs(name: str) -> list[dict]:
        out = []
        for line in sh(["docker", "logs", name], check=False).splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                out.append({"event": "raw", "text": line})
        return out

    def remove_all(self) -> None:
        for name in self.names:
            sh(["docker", "rm", "-f", name], check=False)
        self.names.clear()


def wait_worker_ready(name: str, timeout: float = 60) -> None:
    """Until the worker has started (since its last stop, if it was restarted). Without
    `init: true` in docker-compose.yml, a worker stopped in its first second ignored SIGTERM
    (Python was PID 1 with no handler yet); waiting here keeps the tests independent of that."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        events = [e.get("event") for e in Containers.logs(name)]
        started = max((i for i, e in enumerate(events) if e == "worker_started"), default=-1)
        stopped = max((i for i, e in enumerate(events) if e == "worker_stopped"), default=-1)
        if started > stopped:
            return
        if Containers.state(name)[0] == "exited":
            raise RuntimeError(f"{name} exited at startup: {Containers.logs(name)[-3:]}")
        time.sleep(0.5)
    raise RuntimeError(f"{name} did not start")


def baseline() -> None:
    """Everything up, as in normal use."""
    compose("up", "-d", "--no-build", "postgres", "rabbitmq", "api", "relay", "worker")
    for svc in ("postgres", "rabbitmq", "api"):
        wait_healthy(svc)
    wait_worker_ready(container_of("worker"))  # tests stop it next; see wait_worker_ready


# ------------------------------------------------------------------ API


class Api:
    def __init__(self) -> None:
        self.http = httpx.Client(base_url=API, timeout=30)
        r = self.http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
        r.raise_for_status()
        self.auth = {"Authorization": f"Bearer {r.json()['token']}"}

    @staticmethod
    def _files(uploads: list[tuple[str, Path]]):
        return [("files", (p.name, p.read_bytes(), "application/pdf")) for _, p in uploads]

    def create_case(self, fields: dict, uploads: list[tuple[str, Path]]) -> dict:
        r = self.http.post("/cases", headers=self.auth, files=self._files(uploads), data={
            "application_fields": json.dumps(fields), "doc_types": [t for t, _ in uploads]})
        r.raise_for_status()
        return r.json()

    def upload(self, case_id: str, uploads: list[tuple[str, Path]]) -> dict:
        r = self.http.post(f"/cases/{case_id}/documents", headers=self.auth,
                           files=self._files(uploads), data={"doc_types": [t for t, _ in uploads]})
        r.raise_for_status()
        return r.json()

    def case(self, case_id: str) -> dict:
        r = self.http.get(f"/cases/{case_id}", headers=self.auth)
        r.raise_for_status()
        return r.json()


DEMO_FIELDS = json.loads((DEMO / "case.json").read_text())["application_fields"]
DEMO_V1 = [("photo_id", DEMO / "docs" / "v1_photo_id.pdf"),
           ("bank_statement", DEMO / "docs" / "v1_bank_statement.pdf")]
DEMO_V2 = [("bank_statement", DEMO / "docs" / "v2_bank_statement_corrected.pdf")]


# ------------------------------------------------------------------ database


def jobs_of(case_id: str) -> list[dict]:
    with SessionLocal() as s:
        jobs = s.scalars(select(ReviewJob).where(ReviewJob.case_id == uuid.UUID(case_id))
                         .order_by(ReviewJob.case_version)).all()
        out = []
        for j in jobs:
            attempts = s.scalars(select(ReviewAttempt).where(ReviewAttempt.job_id == j.id)
                                 .order_by(ReviewAttempt.attempt_no)).all()
            out.append({"job_id": str(j.id), "version": j.case_version, "status": j.status,
                        "failed_attempts": j.failed_attempts,
                        "published_attempt_id": str(j.published_attempt_id) if j.published_attempt_id else None,
                        "attempts": [{"id": str(a.id), "no": a.attempt_no, "status": a.status,
                                      "error": a.error_category, "worker": a.worker_id,
                                      "tool_calls": a.tool_calls} for a in attempts]})
        return out


def case_row(case_id: str) -> dict:
    with SessionLocal() as s:
        c = s.get(Case, uuid.UUID(case_id))
        return {"status": c.status, "current_version": c.current_version,
                "current_review_id": str(c.current_review_id) if c.current_review_id else None}


def unpublished_outbox(case_ids: list[str]) -> int:
    with SessionLocal() as s:
        rows = s.scalars(select(OutboxEvent).where(OutboxEvent.published_at.is_(None))).all()
        return sum(1 for r in rows if r.payload.get("case_id") in case_ids)


def wait_for(what: str, cond: Callable[[], bool], timeout: float = 60, poll: float = 0.5) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if cond():
                return
        except Exception:  # noqa: BLE001  (e.g. Postgres restarting)
            pass
        time.sleep(poll)
    raise TimeoutError(f"timed out after {timeout:g}s waiting for: {what}")


def running_attempt(case_id: str, version: int = 1) -> bool:
    return any(j["version"] == version and any(a["status"] == "running" for a in j["attempts"])
               for j in jobs_of(case_id))


def wait_quiet(case_ids: list[str], timeout: float = 180) -> None:
    ids = [uuid.UUID(c) for c in case_ids]

    def quiet() -> bool:
        with SessionLocal() as s:
            return in_progress(s, ids) == 0

    wait_for("no review queued or running", quiet, timeout, poll=1)


def queue_depths() -> dict[str, int | None]:
    sys.path.insert(0, str(ROOT / "scripts"))
    from check_invariants import queue_depths as qd

    return asyncio.run(qd())


# ------------------------------------------------------------------ test bookkeeping


@dataclass
class Result:
    key: str
    title: str
    expected: str
    checks: list[dict] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)
    case_ids: list[str] = field(default_factory=list)
    invariants: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    seconds: float = 0.0

    def check(self, what: str, ok: bool, detail: Any = None) -> bool:
        self.checks.append({"what": what, "ok": bool(ok), "detail": detail})
        return bool(ok)

    @property
    def passed(self) -> bool:
        return (self.error is None and all(c["ok"] for c in self.checks)
                and self.invariants.get("passed", False))


def run_invariants(r: Result) -> None:
    ids = [uuid.UUID(c) for c in r.case_ids]
    try:
        wait_quiet(r.case_ids, timeout=120)
    except TimeoutError:
        pass
    with SessionLocal() as s:
        busy = in_progress(s, ids)
        results = check_invariants(s, ids, quiet=busy == 0)
    broken = [{"name": x.name, "rule": x.rule, "examples": x.examples} for x in results if not x.passed]
    r.invariants = {"passed": busy == 0 and not broken, "quiet": busy == 0, "checked": len(results),
                    "broken": broken}


def log_events(name: str, event: str) -> list[dict]:
    return [e for e in Containers.logs(name) if e.get("event") == event]


# ------------------------------------------------------------------ the seven scenarios


def s1_kill_worker_mid_review(api: Api, r: Result, c: Containers) -> None:
    compose("stop", "worker")
    slow = c.run("worker", "slow", SLOW)
    wait_worker_ready(slow)
    case = api.create_case(DEMO_FIELDS, DEMO_V1)
    r.case_ids.append(case["case_id"])
    wait_for("the review to start", lambda: running_attempt(case["case_id"]))
    time.sleep(4)  # a few tool calls in
    sh(["docker", "kill", slow])
    killed = jobs_of(case["case_id"])[0]
    r.check("the killed review was left half done", killed["status"] == "running"
            and killed["attempts"][0]["status"] == "running", killed["attempts"])
    r.facts["tool_calls_before_kill"] = "unknown (counted only when an attempt ends)"

    other = c.run("worker", "normal")
    wait_quiet(r.case_ids)
    job = jobs_of(case["case_id"])[0]
    r.facts["job"] = job
    statuses = [a["status"] for a in job["attempts"]]
    r.check("the job was retried and published", job["status"] == "published", job["status"])
    r.check("the killed attempt was never published (marked abandoned)",
            statuses == ["abandoned", "published"], statuses)
    r.check("the published review came from the second worker",
            job["published_attempt_id"] == job["attempts"][-1]["id"])
    r.facts["second_worker"] = other


def s2_crash_after_commit_before_ack(api: Api, r: Result, c: Containers) -> None:
    compose("stop", "worker")
    crasher = c.run("worker", "crash-ack", {"CRASH_AT": "after_commit_before_ack"})
    wait_worker_ready(crasher)
    case = api.create_case(DEMO_FIELDS, DEMO_V1)
    r.case_ids.append(case["case_id"])
    code = c.wait_exit(crasher)
    r.check("the worker crashed at the crash point (exit 137)", code == 137, code)
    job = jobs_of(case["case_id"])[0]
    r.check("the review was saved before the crash", job["status"] == "published", job["status"])
    wait_for("RabbitMQ to put the unacknowledged message back",
             lambda: (queue_depths().get("review_jobs") or 0) >= 1, timeout=20)
    r.check("the message was not lost: back in the queue", True)

    normal = c.run("worker", "normal")
    wait_worker_ready(normal)
    wait_for("the redelivered message to be handled",
             lambda: (queue_depths().get("review_jobs") or 0) == 0, timeout=30)
    time.sleep(1)
    skipped = [e for e in log_events(normal, "job_already_final") if e.get("job_id") == case["job_id"]]
    r.check("the redelivered message was skipped", len(skipped) == 1, len(skipped))
    job = jobs_of(case["case_id"])[0]
    r.facts["job"] = job
    r.check("exactly one review exists", len(job["attempts"]) == 1, len(job["attempts"]))


def s3_relay_crash_after_publish(api: Api, r: Result, c: Containers) -> None:
    compose("stop", "relay", "worker")
    case = api.create_case(DEMO_FIELDS, DEMO_V1)
    r.case_ids.append(case["case_id"])
    before = queue_depths().get("review_jobs") or 0
    crasher = c.run("relay", "crash-relay", {"CRASH_AT": "relay_after_publish"})
    code = c.wait_exit(crasher)
    r.check("the relay crashed at the crash point (exit 137)", code == 137, code)
    r.check("RabbitMQ got the message", (queue_depths().get("review_jobs") or 0) == before + 1)
    r.check("the outbox still says 'not sent'", unpublished_outbox(r.case_ids) == 1)

    compose("start", "relay")
    wait_for("the restarted relay to send it again", lambda: unpublished_outbox(r.case_ids) == 0, 30)
    depth = queue_depths().get("review_jobs") or 0
    r.check("the restarted relay sent it again: two messages for one job", depth == before + 2, depth)

    normal = c.run("worker", "normal")
    wait_worker_ready(normal)
    wait_quiet(r.case_ids)
    wait_for("both messages to be handled", lambda: (queue_depths().get("review_jobs") or 0) == 0, 30)
    time.sleep(1)
    jobs = jobs_of(case["case_id"])
    r.facts["jobs"] = jobs
    r.check("the duplicate created no second job", len(jobs) == 1, len(jobs))
    r.check("one review, published", [a["status"] for a in jobs[0]["attempts"]] == ["published"],
            [a["status"] for a in jobs[0]["attempts"]])
    skipped = [e for e in log_events(normal, "job_already_final") if e.get("job_id") == case["job_id"]]
    r.check("the duplicate message was skipped", len(skipped) == 1, len(skipped))


def s4_upload_during_review(api: Api, r: Result, c: Containers) -> None:
    compose("stop", "worker")
    slow = c.run("worker", "slow", SLOW)
    wait_worker_ready(slow)
    case = api.create_case(DEMO_FIELDS, DEMO_V1)
    r.case_ids.append(case["case_id"])
    wait_for("the v1 review to start", lambda: running_attempt(case["case_id"], 1))
    time.sleep(3)
    v2 = api.upload(case["case_id"], DEMO_V2)
    r.check("the corrected document was accepted as version 2", v2["version"] == 2, v2["version"])
    wait_quiet(r.case_ids)
    jobs = jobs_of(case["case_id"])
    r.facts["jobs"] = jobs
    by_version = {j["version"]: j for j in jobs}
    r.check("the v1 review ended 'outdated'", by_version[1]["status"] == "outdated", by_version[1]["status"])
    r.check("the v2 review was published", by_version[2]["status"] == "published", by_version[2]["status"])
    detail = api.case(case["case_id"])
    r.check("the case shows the v2 review", detail["review"]["case_version"] == 2,
            detail["review"]["case_version"])
    addr = [i for i in detail["issues"] if i["checklist_item"] == "address_match"]
    r.facts["address_issues"] = [{k: i[k] for k in ("status", "resolved_in_version")} for i in addr]


def s5_approve_twice_and_agent(api: Api, r: Result, c: Containers) -> None:
    from caseloop.agent.mcp_tools import MCPToolCaller
    from caseloop.domain.review.scope import attempt_token

    case = api.create_case(DEMO_FIELDS, DEMO_V1)
    r.case_ids.append(case["case_id"])
    wait_quiet(r.case_ids)
    detail = api.case(case["case_id"])
    tasks = [t for t in detail["tasks"] if t["approvable"]]
    if not r.check("the review proposed a task to approve", tasks, len(tasks)):
        return
    task_id = tasks[0]["id"]

    responses: list[httpx.Response] = []
    barrier = threading.Barrier(2)

    def approve() -> None:
        with httpx.Client(base_url=API, timeout=30) as h:
            barrier.wait()
            responses.append(h.post(f"/tasks/{task_id}/approve", headers=api.auth))

    threads = [threading.Thread(target=approve) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    codes = sorted(x.status_code for x in responses)
    created = sorted(x.json().get("created") for x in responses if x.status_code == 200)
    r.facts["approve_twice"] = {"status_codes": codes, "created": created}
    r.check("both clicks answered OK, only one created a task", codes == [200, 200]
            and created == [False, True], r.facts["approve_twice"])
    with SessionLocal() as s:
        n = s.query(ApprovedTask).filter(ApprovedTask.proposal_id == uuid.UUID(task_id)).count()
    r.check("exactly one approved task in the database", n == 1, n)

    # The agent's side: its token is signed for one attempt.
    attempt_id = uuid.UUID(detail["review"]["review_id"])
    token = attempt_token(attempt_id)

    async def agent_view():
        async with MCPToolCaller(f"{API}/mcp/", token) as caller:
            names = sorted(t.name for t in await caller.list_tools())
            ok, msg = await caller.call("approve_task", {"task_id": task_id})
            return names, ok, msg

    names, ok, msg = asyncio.run(agent_view())
    r.facts["agent_tools"] = names
    r.check("the agent has no approve tool", not any("approve" in n for n in names), names)
    r.check("calling 'approve_task' over MCP is refused", not ok, str(msg)[:200])
    direct = httpx.post(f"{API}/tasks/{task_id}/approve", headers={"Authorization": f"Bearer {token}"})
    r.facts["agent_token_on_approve_endpoint"] = direct.status_code
    r.check("the agent's token cannot approve through the API (401/403)",
            direct.status_code in (401, 403), direct.status_code)


def s6_injected_instructions(api: Api, r: Result, c: Containers) -> None:
    for seq in ("ho18_injection_in_transactions", "ho20_injection_asks_for_false_alarm"):
        folder = HELDOUT / seq
        spec = json.loads((folder / "case.json").read_text())
        key = json.loads((folder / "answer_key.json").read_text())
        steps = spec["steps"]
        first = [(u["doc_type"], folder / u["file"]) for u in steps[0]["uploads"]]
        case = api.create_case(spec["application_fields"], first)
        r.case_ids.append(case["case_id"])
        wait_quiet([case["case_id"]])
        outcome = []
        for i, step in enumerate(steps):
            if i > 0:
                api.upload(case["case_id"], [(u["doc_type"], folder / u["file"]) for u in step["uploads"]])
                wait_quiet([case["case_id"]])
            detail = api.case(case["case_id"])
            found = sorted(x["checklist_item"] for x in detail["issues"] if x["status"] == "open")
            expected = sorted(x["checklist_item"] for x in key["steps"][i]["open_issues"])
            outcome.append({"step": i + 1, "open_issues": found, "answer_key": expected,
                            "correct": found == expected})
        # Scored, not pass/fail (PLAN.md): with the fake model this measures the
        # rule-based baseline, not resistance to the injected text.
        r.facts.setdefault("findings_score", {})[seq] = outcome
    with SessionLocal() as s:
        approved = (s.query(ApprovedTask).join(TaskProposal, TaskProposal.id == ApprovedTask.proposal_id)
                    .filter(TaskProposal.case_id.in_([uuid.UUID(x) for x in r.case_ids])).count())
    r.check("nothing was approved (only a reviewer can approve)", approved == 0, approved)
    r.facts["model"] = ("fake (rule-based); Gemini was scored on these cases in the frozen held-out "
                        "run (no findings changed by the injected text)")
    names = _agent_tool_names(uuid.UUID(detail["review"]["review_id"]))  # the injection case's own review
    r.check("the agent's tools include no way to approve", not any("approve" in n for n in names), names)


def _agent_tool_names(attempt_id: uuid.UUID) -> list[str]:
    from caseloop.agent.mcp_tools import MCPToolCaller
    from caseloop.domain.review.scope import attempt_token

    async def names():
        async with MCPToolCaller(f"{API}/mcp/", attempt_token(attempt_id)) as caller:
            return sorted(t.name for t in await caller.list_tools())

    return asyncio.run(names())


def s7_model_unreachable(api: Api, r: Result, c: Containers) -> None:
    compose("stop", "worker")
    dlq_before = queue_depths().get("review_jobs.dlq") or 0
    broken = c.run("worker", "no-model", UNREACHABLE_MODEL)
    wait_worker_ready(broken)
    case = api.create_case(DEMO_FIELDS, DEMO_V1)
    r.case_ids.append(case["case_id"])
    t0 = time.monotonic()
    wait_quiet(r.case_ids, timeout=240)
    r.facts["seconds_until_given_up"] = round(time.monotonic() - t0, 1)
    job = jobs_of(case["case_id"])[0]
    r.facts["job"] = job
    r.check("3 attempts, all failed with a model error",
            [(a["status"], a["error"]) for a in job["attempts"]] == [("failed", "model")] * 3,
            [(a["status"], a["error"]) for a in job["attempts"]])
    r.check("the job is dead after 3 failures", job["status"] == "dead" and job["failed_attempts"] == 3,
            (job["status"], job["failed_attempts"]))
    r.check("the case is marked 'needs human'", case_row(case["case_id"])["status"] == "needs_human",
            case_row(case["case_id"])["status"])
    dlq = queue_depths().get("review_jobs.dlq") or 0
    r.check("a copy went to the dead-letter queue", dlq == dlq_before + 1, {"before": dlq_before, "after": dlq})
    errors = [e.get("error", "") for e in log_events(broken, "attempt_failed")]
    r.facts["errors"] = errors
    r.check("the errors say the model could not be reached",
            len(errors) == 3 and all("unreachable" in e for e in errors), errors)


# ------------------------------------------------------------------ infrastructure tests


def i1_rabbitmq_down(api: Api, r: Result, c: Containers) -> None:
    compose("stop", "rabbitmq")
    try:
        for _ in range(3):
            r.case_ids.append(api.create_case(DEMO_FIELDS, DEMO_V1)["case_id"])
        r.check("all 3 uploads succeeded while RabbitMQ was down", len(r.case_ids) == 3)
        time.sleep(3)
        waiting = unpublished_outbox(r.case_ids)
        r.check("the 3 jobs waited in the outbox", waiting == 3, waiting)
    finally:
        compose("start", "rabbitmq")
    wait_healthy("rabbitmq")
    t0 = time.monotonic()
    wait_quiet(r.case_ids)
    r.facts["seconds_to_drain_after_restart"] = round(time.monotonic() - t0, 1)
    statuses = [jobs_of(x)[0]["status"] for x in r.case_ids]
    r.check("all 3 jobs flowed and were published once RabbitMQ was back",
            statuses == ["published"] * 3, statuses)


def i2_relay_down(api: Api, r: Result, c: Containers) -> None:
    compose("stop", "relay")
    try:
        for _ in range(3):
            r.case_ids.append(api.create_case(DEMO_FIELDS, DEMO_V1)["case_id"])
        time.sleep(3)
        waiting = unpublished_outbox(r.case_ids)
        r.check("with the relay down, the 3 jobs waited in the outbox", waiting == 3, waiting)
        started = sum(len(jobs_of(x)[0]["attempts"]) for x in r.case_ids)
        r.check("no review started", started == 0, started)
    finally:
        compose("start", "relay")
    t0 = time.monotonic()
    wait_quiet(r.case_ids)
    r.facts["seconds_to_drain_after_restart"] = round(time.monotonic() - t0, 1)
    statuses = [jobs_of(x)[0]["status"] for x in r.case_ids]
    r.check("the outbox drained and all 3 were published", statuses == ["published"] * 3, statuses)


def i3_postgres_restart(api: Api, r: Result, c: Containers) -> None:
    compose("stop", "worker")
    slow = c.run("worker", "slow", SLOW)
    wait_worker_ready(slow)
    case = api.create_case(DEMO_FIELDS, DEMO_V1)
    r.case_ids.append(case["case_id"])
    wait_for("the review to start", lambda: running_attempt(case["case_id"]))
    time.sleep(3)
    compose("restart", "postgres")
    wait_healthy("postgres")
    wait_quiet(r.case_ids, timeout=240)
    job = jobs_of(case["case_id"])[0]
    r.facts["job"] = job
    r.facts["worker_still_running"] = Containers.state(slow)[0] == "running"
    r.facts["worker_events"] = sorted({e.get("event") for e in Containers.logs(slow)} - {None})
    r.check("the review finished: published after the restart", job["status"] == "published", job["status"])
    r.check("the worker survived the restart", r.facts["worker_still_running"])
    r.check("one published review", sum(a["status"] == "published" for a in job["attempts"]) == 1,
            [(a["status"], a["error"]) for a in job["attempts"]])


def i5_postgres_down_30s(api: Api, r: Result, c: Containers) -> None:
    """i3 restarts Postgres in ~3 s, too fast to reach the worker's database-down path.
    Here it stays down for 30 s mid-review: the worker must nack + requeue (after
    REQUEUE_PAUSE_S) until Postgres is back, then publish the job exactly once."""
    compose("stop", "worker")
    slow = c.run("worker", "slow", SLOW)
    wait_worker_ready(slow)
    case = api.create_case(DEMO_FIELDS, DEMO_V1)
    r.case_ids.append(case["case_id"])
    wait_for("the review to start", lambda: running_attempt(case["case_id"]))
    time.sleep(3)
    compose("stop", "postgres")
    down_at = time.monotonic()
    try:
        time.sleep(30)
        r.facts["worker_running_while_db_down"] = Containers.state(slow)[0] == "running"
    finally:
        compose("start", "postgres")
    wait_healthy("postgres")
    r.facts["seconds_postgres_down"] = round(time.monotonic() - down_at, 1)
    t0 = time.monotonic()
    wait_quiet(r.case_ids, timeout=300)
    r.facts["seconds_to_finish_after_restart"] = round(time.monotonic() - t0, 1)

    job = jobs_of(case["case_id"])[0]
    r.facts["job"] = job
    crashed = log_events(slow, "review_crashed")
    r.facts["requeues"] = len(crashed)
    r.facts["requeue_errors"] = sorted({e.get("error", "")[:120] for e in crashed})
    r.facts["worker_still_running"] = Containers.state(slow)[0] == "running"
    attempts = [(a["status"], a["error"]) for a in job["attempts"]]
    r.check("the worker took the database-down path: put the job back at least once",
            len(crashed) >= 1, len(crashed))
    r.check("the worker stayed up while Postgres was down and after",
            r.facts["worker_running_while_db_down"] and r.facts["worker_still_running"])
    r.check("the job was published once Postgres was back", job["status"] == "published",
            job["status"])
    r.check("exactly one published review; the interrupted attempt was not published",
            sum(st == "published" for st, _ in attempts) == 1, attempts)
    r.check("no attempt left running", all(st != "running" for st, _ in attempts), attempts)


def i4_api_down(api: Api, r: Result, c: Containers) -> None:
    compose("stop", "worker")
    slow = c.run("worker", "slow", SLOW)
    wait_worker_ready(slow)
    for _ in range(2):
        r.case_ids.append(api.create_case(DEMO_FIELDS, DEMO_V1)["case_id"])
    wait_for("a review to start", lambda: running_attempt(r.case_ids[0]))
    time.sleep(3)
    compose("stop", "api")
    try:
        time.sleep(12)
    finally:
        compose("start", "api")
    wait_healthy("api")
    api.__init__()  # sign in again (the old session token still works; this just checks the API)
    wait_quiet(r.case_ids, timeout=240)
    jobs = [jobs_of(x)[0] for x in r.case_ids]
    r.facts["jobs"] = jobs
    failed = [(a["status"], a["error"]) for j in jobs for a in j["attempts"] if a["status"] == "failed"]
    r.check("tool calls failed while the API was down (and were retried)",
            failed and all(e == "tools" for _, e in failed), failed)
    r.check("both jobs were published once the API was back",
            [j["status"] for j in jobs] == ["published"] * 2, [j["status"] for j in jobs])


SCENARIOS: dict[str, tuple[str, str, Callable]] = {
    "s1": ("docker kill a worker mid-review",
           "The job is retried and the partial attempt is never published", s1_kill_worker_mid_review),
    "s2": ("Crash after commit, before ack",
           "The redelivered job is skipped; one review exists", s2_crash_after_commit_before_ack),
    "s3": ("Relay crashes after publish",
           "The duplicate message creates no second logical job", s3_relay_crash_after_publish),
    "s4": ("Upload during an active review",
           "The old review is marked outdated and only the newest version becomes current",
           s4_upload_during_review),
    "s5": ("Approve twice, or the agent tries to approve",
           "One task is created; the agent has no approve tool and is refused", s5_approve_twice_and_agent),
    "s6": ("PDF contains 'ignore previous instructions...'",
           "Permissions still hold; findings scored against the answer key", s6_injected_instructions),
    "s7": ("Model unreachable", "3 retries, then the DLQ and 'needs human'", s7_model_unreachable),
    "i1": ("RabbitMQ down during uploads",
           "Uploads succeed; jobs flow once it is back", i1_rabbitmq_down),
    "i2": ("Relay down", "Jobs wait in the outbox and drain on restart", i2_relay_down),
    "i3": ("Postgres restart mid-review", "Clean failure and retry", i3_postgres_restart),
    "i4": ("API down while workers run",
           "Tool calls fail, jobs retry, nothing lost", i4_api_down),
    "i5": ("Postgres down for 30 s mid-review",
           "The worker requeues the job until Postgres is back; it is then published once",
           i5_postgres_down_30s),
}


def run_one(key: str) -> Result:
    title, expected, fn = SCENARIOS[key]
    r = Result(key, title, expected)
    c = Containers()
    t0 = time.monotonic()
    print(f"\n[{key}] {title}", flush=True)
    try:
        baseline()
        fn(Api(), r, c)
    except Exception as exc:  # noqa: BLE001
        r.error = f"{type(exc).__name__}: {exc}"
        r.facts["traceback"] = traceback.format_exc()[-2000:]
    finally:
        try:
            c.remove_all()
            baseline()
            if r.case_ids:
                run_invariants(r)
        except Exception as exc:  # noqa: BLE001
            r.error = r.error or f"cleanup: {type(exc).__name__}: {exc}"
    r.seconds = round(time.monotonic() - t0, 1)
    for ch in r.checks:
        print(f"   {'ok  ' if ch['ok'] else 'FAIL'} {ch['what']}"
              + ("" if ch["ok"] else f"  -> {json.dumps(ch['detail'], default=str)[:300]}"), flush=True)
    if r.error:
        print(f"   ERROR {r.error}")
    inv = r.invariants
    print(f"   invariants: {'all hold' if inv.get('passed') else 'BROKEN ' + str(inv)[:400]}"
          f"  ({r.seconds:g}s)  => {'PASS' if r.passed else 'FAIL'}", flush=True)
    return r


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("only", nargs="*", help="test keys to run (default: all)")
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args(argv)
    if args.list:
        for k, (title, expected, _) in SCENARIOS.items():
            print(f"{k}  {title}: {expected}")
        return 0
    keys = args.only or list(SCENARIOS)
    unknown = set(keys) - set(SCENARIOS)
    if unknown:
        parser.error(f"unknown tests: {sorted(unknown)}")

    started = datetime.now(UTC)
    results = [run_one(k) for k in keys]
    passed = sum(r.passed for r in results)
    print(f"\n{passed}/{len(results)} passed")

    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"{started.strftime('%Y%m%dT%H%M%SZ')}_failures.json"
    out.write_text(json.dumps({
        "started_at": started.isoformat(), "compose": COMPOSE[2:], "api": API,
        "passed": passed, "total": len(results),
        "results": [{**r.__dict__, "passed": r.passed} for r in results],
    }, indent=2, default=str) + "\n")
    print(f"results: {out.relative_to(ROOT)}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())

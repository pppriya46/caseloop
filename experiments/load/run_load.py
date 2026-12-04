"""Load test: how review speed changes with the number of workers.

    uv run python experiments/load/run_load.py                                # 500 jobs, 1 2 4 8 16 workers, 3 runs
    uv run python experiments/load/run_load.py --jobs 20 --workers 1,2 --runs 1   # quick check

Needs the images built and the demo reviewer seeded (same as the failure tests).
Uses the fake model with a fixed delay per turn (--latency), so it costs nothing.
--model gemini uses real Gemini and COSTS MONEY (about $0.013 per review; each worker is
capped by deploy/compose.load.yml). Retries after rate limits are counted from the logs.
--kill-every 5 is the crash test: every 5 seconds a random worker is killed without warning
(like a power cut) and started again 2 seconds later.

Each run:
 1. starts N fresh workers and waits until all of them are ready;
 2. stops the relay and creates the cases through the API: the jobs wait in the outbox;
 3. starts the relay, which hands all jobs to RabbitMQ at once. The clock starts here,
    so neither creating cases nor starting workers is part of the measurement;
 4. samples the queue depth and the CPU use of every container until all jobs are final;
 5. runs the invariant checker on the cases of this run.

Results: experiments/results/<time>_load.json, saved after every run, so a run that is
stopped half way keeps what it has. At the end the normal fake-model stack is restored.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import statistics
import sys
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[2]
os.environ["FAILURE_COMPOSE_FILES"] = "docker-compose.yml,deploy/compose.load.yml"
sys.path.insert(0, str(ROOT / "experiments" / "failures"))

import run_failures as ft  # noqa: E402  (docker, API and waiting helpers)

from caseloop.core.queue import Topology  # noqa: E402
from caseloop.db.models import OutboxEvent, ReviewAttempt, ReviewJob  # noqa: E402
from caseloop.db.session import SessionLocal  # noqa: E402
from caseloop.domain.invariants import check_invariants, in_progress  # noqa: E402

NORMAL_STACK = ["docker", "compose", "-f", "docker-compose.yml", "-f", "deploy/compose.fake.yml"]


# ------------------------------------------------------------------ the stack


def start_workers(n: int) -> None:
    ft.compose("up", "-d", "--no-build", "--no-deps", "--force-recreate", "--scale", f"worker={n}", "worker")
    ids = ft.compose("ps", "-q", "worker").split()
    if len(ids) != n:
        raise RuntimeError(f"expected {n} workers, found {len(ids)}")
    for cid in ids:
        ft.wait_worker_ready(cid)


def restore() -> None:
    ft.sh(NORMAL_STACK + ["up", "-d", "--no-build", "--scale", "worker=1"], check=False, timeout=600)


# ------------------------------------------------------------------ sampling


class Sampler:
    """Queue depth every 2 s and container CPU (docker stats takes about 2 s per sample)."""

    def __init__(self) -> None:
        self.stop = threading.Event()
        self.t0 = time.monotonic()
        self.queue: list[dict] = []
        self.cpu: list[dict] = []
        self.threads = [threading.Thread(target=f, daemon=True) for f in (self._queue, self._cpu)]

    def __enter__(self) -> Sampler:
        for t in self.threads:
            t.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop.set()
        for t in self.threads:
            t.join(timeout=15)

    def _queue(self) -> None:
        name = Topology().jobs
        while not self.stop.is_set():
            try:
                depth = ft.queue_depths()[name]
                self.queue.append({"t": round(time.monotonic() - self.t0, 1), "waiting": depth})
            except Exception:  # noqa: BLE001  (a missed sample does not matter)
                pass
            self.stop.wait(2)

    def _cpu(self) -> None:
        while not self.stop.is_set():
            try:
                out = ft.sh(["docker", "stats", "--no-stream", "--format", "{{.Name}} {{.CPUPerc}}"])
                row: dict[str, float] = {}
                for line in out.splitlines():
                    name, cpu = line.split()
                    if name.startswith("caseloop-"):
                        service = name.removeprefix("caseloop-").rsplit("-", 1)[0]
                        row[service] = round(row.get(service, 0) + float(cpu.rstrip("%")), 1)
                self.cpu.append({"t": round(time.monotonic() - self.t0, 1), **row})
            except Exception:  # noqa: BLE001
                pass
            self.stop.wait(1)


class Killer:
    """Crash test: kills a random worker every few seconds, then starts it again."""

    def __init__(self, every_s: float) -> None:
        self.every_s, self.kills, self.stop = every_s, 0, threading.Event()
        self.ids = ft.compose("ps", "-q", "worker").split()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self) -> Killer:
        if self.every_s:
            self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop.set()
        if self.every_s:
            self.thread.join(timeout=60)

    def _run(self) -> None:
        rng = random.Random(1)
        while not self.stop.wait(self.every_s):
            cid = rng.choice(self.ids)
            ft.sh(["docker", "kill", cid], check=False)
            self.kills += 1
            time.sleep(2)
            ft.sh(["docker", "start", cid], check=False)


# ------------------------------------------------------------------ measuring


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return round(values[0], 2)
    return round(statistics.quantiles(values, n=100, method="inclusive")[int(p) - 1], 2)


def measure(case_ids: list[uuid.UUID]) -> dict:
    wanted = {str(c) for c in case_ids}
    with SessionLocal() as s:
        jobs = s.scalars(select(ReviewJob).where(ReviewJob.case_id.in_(case_ids))).all()
        attempts = s.scalars(select(ReviewAttempt)
                             .where(ReviewAttempt.job_id.in_([j.id for j in jobs]))).all()
        sent = {r.payload["job_id"]: r.published_at
                for r in s.scalars(select(OutboxEvent).where(
                    OutboxEvent.payload["case_id"].astext.in_(wanted))).all()}

    start = min(sent.values())
    done = [j for j in jobs if j.finished_at]
    end = max(j.finished_at for j in done)
    total = [(j.finished_at - sent[str(j.id)]).total_seconds() for j in done]
    review = [(a.finished_at - a.started_at).total_seconds()
              for a in attempts if a.finished_at and a.status == "published"]
    seconds = (end - start).total_seconds()
    published = sum(1 for j in jobs if j.status == "published")
    return {
        "jobs_by_status": dict(Counter(j.status for j in jobs)),
        "attempts_by_status": dict(Counter(a.status for a in attempts)),
        "errors": dict(Counter(a.error_category for a in attempts if a.error_category)),
        "seconds": round(seconds, 1),
        "reviews_per_minute": round(published / seconds * 60, 1),
        "end_to_end_s": {"p50": percentile(total, 50), "p95": percentile(total, 95)},
        "review_only_s": {"p50": percentile(review, 50), "p95": percentile(review, 95)},
        "model_calls_per_review": round(sum(a.model_calls for a in attempts) / max(published, 1), 2),
        "tool_calls_per_review": round(sum(a.tool_calls for a in attempts) / max(published, 1), 2),
        "model_ids": sorted({a.model_id for a in attempts if a.model_id}),
        "input_tokens": sum(a.input_tokens for a in attempts),
        "output_tokens": sum(a.output_tokens for a in attempts),
        "reviews_per_worker": sorted(Counter(a.worker_id for a in attempts).values(), reverse=True),
    }


def one_run(api: ft.Api, workers: int, jobs: int, latency: float, kill_every: float = 0) -> dict:
    start_workers(workers)
    ft.compose("stop", "relay")
    t = time.monotonic()
    with ThreadPoolExecutor(8) as pool:
        created = list(pool.map(lambda _: api.create_case(ft.DEMO_FIELDS, ft.DEMO_V1), range(jobs)))
    submit_s = time.monotonic() - t
    case_ids = [uuid.UUID(c["case_id"]) for c in created]

    # Generous: 25 turns per review plus a fixed allowance; a stuck run should still end.
    timeout = 300 + jobs * (25 * latency + 5) / workers
    with Sampler() as sampler, Killer(kill_every) as killer:
        ft.compose("start", "relay")

        def finished() -> bool:
            with SessionLocal() as s:
                return in_progress(s, case_ids) == 0

        ft.wait_for("all jobs to be final", finished, timeout, poll=2)

    retries = Counter(e.get("reason") for cid in ft.compose("ps", "-q", "worker").split()
                      for e in ft.log_events(cid, "gemini_retry"))
    with SessionLocal() as s:
        broken = [r.name for r in check_invariants(s, case_ids, quiet=True) if not r.passed]
    return {"workers": workers, "jobs": jobs, "create_cases_s": round(submit_s, 1), **measure(case_ids),
            "workers_killed": killer.kills, "invariants_broken": broken, "model_retries": dict(retries), "queue": sampler.queue, "cpu_percent": sampler.cpu}


# ------------------------------------------------------------------ main


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--jobs", type=int, default=500)
    p.add_argument("--workers", default="1,2,4,8,16", help="comma-separated worker counts")
    p.add_argument("--runs", type=int, default=3, help="repeats of every worker count")
    p.add_argument("--latency", type=float, default=0.2, help="fake model: seconds per turn")
    p.add_argument("--kill-every", type=float, default=0, help="crash test: seconds between kills")
    p.add_argument("--model", choices=["fake", "gemini"], default="fake")
    args = p.parse_args()
    counts = [int(w) for w in args.workers.split(",")]
    os.environ["LOAD_MODEL"] = args.model
    os.environ["LOAD_LATENCY_S"] = str(args.latency)  # read by deploy/compose.load.yml

    started = datetime.now(UTC)
    out = ft.RESULTS / f"{started:%Y%m%dT%H%M%SZ}_load.json"
    cpus, memory = ft.sh(["docker", "info", "--format", "{{.NCPU}} {{.MemTotal}}"]).splitlines()[0].split()
    report = {"started_at": started.isoformat(),
              "machine": {"host": platform.node(), "cpus": int(cpus), "memory_gb": round(int(memory) / 1e9, 1)},
              "settings": {"jobs": args.jobs, "workers": counts, "runs": args.runs,
                           "model": args.model,
                           "latency_s_per_turn": args.latency if args.model == "fake" else None, "documents_per_case": len(ft.DEMO_V1)},
              "runs": []}
    ok = True
    try:
        ft.compose("up", "-d", "--no-build", "postgres", "rabbitmq", "api", "relay")
        for svc in ("postgres", "rabbitmq", "api"):
            ft.wait_healthy(svc)
        with SessionLocal() as s:
            if in_progress(s):
                print("Reviews are still queued or running. Wait until the system is quiet, then try again.")
                return 2
        api = ft.Api()
        for run in range(1, args.runs + 1):
            for n in counts:
                print(f"run {run}/{args.runs}, {n:>2} workers, {args.jobs} jobs ... ", end="", flush=True)
                r = {"run": run, **one_run(api, n, args.jobs, args.latency, args.kill_every)}
                report["runs"].append(r)
                out.write_text(json.dumps(report, indent=2, default=str) + "\n")
                good = r["jobs_by_status"] == {"published": args.jobs} and not r["invariants_broken"]
                ok = ok and good
                print(f"{r['reviews_per_minute']:>6} reviews/min, one review p50 {r['review_only_s']['p50']} s, "
                      f"p95 {r['review_only_s']['p95']} s, {'OK' if good else 'PROBLEM: see the results file'}")
    finally:
        print("Putting the normal stack back ...")
        restore()
    print(f"Results: {out.relative_to(ROOT)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

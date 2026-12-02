"""Check the system's invariants: run after every failure test and experiment.

    uv run python scripts/check_invariants.py                      # whole database
    uv run python scripts/check_invariants.py --since 10m          # cases created in the last 10 minutes
    uv run python scripts/check_invariants.py --wait 120 --json out.json

--wait N  first waits up to N seconds until no review is queued or running and the
          outbox is empty (otherwise "every job final" cannot hold yet).
Exit code 0 = all invariants hold, 1 = at least one is broken, 2 = never became quiet.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from caseloop.core import config
from caseloop.db.models import Case, ReviewJob
from caseloop.db.session import SessionLocal
from caseloop.domain.invariants import check_invariants, in_progress


def parse_since(value: str) -> datetime:
    m = re.fullmatch(r"(\d+)([smhd])", value)
    if not m:
        return datetime.fromisoformat(value)
    n, unit = int(m.group(1)), m.group(2)
    seconds = n * {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
    return datetime.now(UTC) - timedelta(seconds=seconds)


async def queue_depths() -> dict[str, int | None]:
    from caseloop.core.queue import Topology, connect

    topo = Topology()
    try:
        connection = await asyncio.wait_for(connect(config.RABBITMQ_URL), 5)
    except Exception:  # noqa: BLE001
        return {name: None for name in topo.all_queues}
    out: dict[str, int | None] = {}
    async with connection:
        for name in topo.all_queues:
            channel = await connection.channel()
            try:
                out[name] = (await channel.declare_queue(name, passive=True)).declaration_result.message_count
            except Exception:  # noqa: BLE001
                out[name] = None
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--since", help="only cases created after this (e.g. 10m, 2h, or an ISO time)")
    parser.add_argument("--wait", type=float, default=0, help="seconds to wait for the system to be quiet")
    parser.add_argument("--json", type=Path, help="also write the results to this file")
    args = parser.parse_args(argv)

    with SessionLocal() as s:
        case_ids = None
        if args.since:
            case_ids = list(s.scalars(select(Case.id).where(Case.created_at >= parse_since(args.since))))
        deadline = time.monotonic() + args.wait
        busy = in_progress(s, case_ids)
        while busy and time.monotonic() < deadline:
            time.sleep(1)
            s.expire_all()
            busy = in_progress(s, case_ids)
        quiet = busy == 0
        results = check_invariants(s, case_ids, quiet=quiet)
        dead_jobs = s.query(ReviewJob).filter(ReviewJob.status == "dead").count()

    queues = asyncio.run(queue_depths())
    waiting = {k: v for k, v in queues.items() if not k.endswith(".dlq")}

    scope = f"{len(case_ids)} cases since {args.since}" if case_ids is not None else "all cases"
    print(f"Invariants ({scope}){'' if quiet else f' -- NOT QUIET: {busy} still in progress'}")
    for r in results:
        print(f"  {'PASS' if r.passed else 'FAIL'}  {r.name:36} {r.rule}")
        for e in r.examples:
            print(f"          {e}")
    print("Queues")
    for name, n in queues.items():
        print(f"  {'?' if n is None else n:>4}  {name}")
    if quiet and any(waiting.values()):
        print("  NOTE  messages are still waiting although no job is in progress")
    print(f"  dead jobs in the database: {dead_jobs} (each one was copied to the dead-letter queue when it failed; that queue can be emptied after a look)")

    broken = [r for r in results if not r.passed]
    summary = {
        "checked_at": datetime.now(UTC).isoformat(), "scope": scope, "quiet": quiet,
        "in_progress": busy, "passed": not broken and quiet,
        "invariants": [r.__dict__ for r in results], "queues": queues, "dead_jobs": dead_jobs,
    }
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(summary, indent=2, default=str) + "\n")
    print(f"\n{'ALL INVARIANTS HOLD' if not broken and quiet else f'{len(broken)} BROKEN' if broken else 'NOT QUIET'}")
    return 0 if not broken and quiet else (1 if broken else 2)


if __name__ == "__main__":
    sys.exit(main())

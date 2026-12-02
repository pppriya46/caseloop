"""System invariants: what must be true in the database once the system is quiet.

Run after every failure test and experiment (scripts/check_invariants.py). Each
check is a SQL query that returns the rows that BREAK the rule, so "passed"
means "no offending rows". The database's own unique constraints already
prevent some of these; checking them anyway turns the correctness argument
into evidence.

Scope: pass `case_ids` to check only the cases a test created (the dev
database also holds older data).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class Invariant:
    name: str
    rule: str  # plain-language statement of what must hold
    sql: str  # returns one row per violation: (id, detail)
    needs_quiet: bool = False  # only meaningful once no review is in progress


@dataclass
class InvariantResult:
    name: str
    rule: str
    passed: bool
    violations: int
    examples: list[str] = field(default_factory=list)


# Every query gets :scoped (bool) and :case_ids (uuid[]); "c" is the case table.
_SCOPE = "(NOT :scoped OR c.id = ANY(CAST(:case_ids AS uuid[])))"

INVARIANTS: list[Invariant] = [
    Invariant(
        "every_job_final",
        "Every review job has ended: published, outdated (a newer version arrived) or dead (failed 3 times).",
        f"""SELECT j.id, j.status FROM review_jobs j JOIN cases c ON c.id = j.case_id
            WHERE {_SCOPE} AND j.status NOT IN ('published', 'outdated', 'dead')""",
        needs_quiet=True,
    ),
    Invariant(
        "one_job_per_version",
        "Every case version has exactly one review job (duplicate messages never create a second).",
        f"""SELECT v.case_id || ' v' || v.version, count(j.id) FROM case_versions v
            JOIN cases c ON c.id = v.case_id LEFT JOIN review_jobs j
              ON j.case_id = v.case_id AND j.case_version = v.version
            WHERE {_SCOPE} GROUP BY v.case_id, v.version HAVING count(j.id) <> 1""",
    ),
    Invariant(
        "one_published_review_per_job",
        "A job has at most one published attempt; it has one exactly when the job is published, and the job points to it.",
        f"""SELECT j.id, j.status || ', published attempts: ' || count(a.id) FROM review_jobs j
            JOIN cases c ON c.id = j.case_id
            LEFT JOIN review_attempts a ON a.job_id = j.id AND a.status = 'published'
            WHERE {_SCOPE}
            GROUP BY j.id, j.status, j.published_attempt_id
            HAVING count(a.id) > 1
               OR (j.status = 'published') <> (count(a.id) = 1)
               OR (count(a.id) = 1 AND j.published_attempt_id IS DISTINCT FROM max(a.id::text)::uuid)""",
    ),
    Invariant(
        "current_review_is_published",
        "The review a case shows is a published review of that same case.",
        f"""SELECT c.id, a.status FROM cases c
            JOIN review_attempts a ON a.id = c.current_review_id
            JOIN review_jobs j ON j.id = a.job_id
            WHERE {_SCOPE} AND (a.status <> 'published' OR j.case_id <> c.id OR j.status <> 'published')""",
    ),
    Invariant(
        "current_review_is_newest",
        "No outdated review is shown: the case shows the newest published version.",
        f"""SELECT c.id, 'shows v' || shown.case_version || ', newest published v' || max(j.case_version)
            FROM cases c
            LEFT JOIN review_attempts sa ON sa.id = c.current_review_id
            LEFT JOIN review_jobs shown ON shown.id = sa.job_id
            JOIN review_jobs j ON j.case_id = c.id AND j.status = 'published'
            WHERE {_SCOPE}
            GROUP BY c.id, shown.case_version
            HAVING shown.case_version IS DISTINCT FROM max(j.case_version)""",
    ),
    Invariant(
        "latest_version_reviewed_or_flagged",
        "The latest version's review was published, or failed and the case is marked 'needs human'.",
        f"""SELECT c.id, j.status || ', case ' || c.status FROM cases c
            JOIN review_jobs j ON j.case_id = c.id AND j.case_version = c.current_version
            WHERE {_SCOPE} AND NOT (j.status = 'published'
                                 OR (j.status = 'dead' AND c.status = 'needs_human'))""",
        needs_quiet=True,
    ),
    Invariant(
        "no_attempt_left_running",
        "When a job has ended, none of its attempts is still marked running (e.g. one from a killed worker).",
        f"""SELECT a.id, 'job ' || j.status FROM review_attempts a
            JOIN review_jobs j ON j.id = a.job_id JOIN cases c ON c.id = j.case_id
            WHERE {_SCOPE} AND a.status = 'running' AND j.status IN ('published', 'outdated', 'dead')""",
    ),
    Invariant(
        "one_approval_per_task",
        "Approving twice never creates two approved tasks.",
        f"""SELECT t.proposal_id, count(*) FROM approved_tasks t
            JOIN task_proposals p ON p.id = t.proposal_id JOIN cases c ON c.id = p.case_id
            WHERE {_SCOPE} GROUP BY t.proposal_id HAVING count(*) > 1""",
    ),
    Invariant(
        "one_live_task_per_issue",
        "An issue has at most one task that is not withdrawn.",
        f"""SELECT p.issue_id, count(*) FROM task_proposals p JOIN cases c ON c.id = p.case_id
            WHERE {_SCOPE} AND p.status <> 'withdrawn' GROUP BY p.issue_id HAVING count(*) > 1""",
    ),
    Invariant(
        "outbox_drained",
        "Every outbox message was handed to RabbitMQ (none left behind).",
        f"""SELECT o.id::text, o.created_at::text FROM outbox_events o
            JOIN cases c ON c.id = (o.payload->>'case_id')::uuid
            WHERE {_SCOPE} AND o.published_at IS NULL""",
        needs_quiet=True,
    ),
]


def check_invariants(session: Session, case_ids: Sequence[uuid.UUID] | None = None,
                     *, quiet: bool = True, max_examples: int = 5) -> list[InvariantResult]:
    """quiet=False skips the checks that only hold once nothing is in progress."""
    params = {"scoped": case_ids is not None, "case_ids": list(case_ids or [])}
    results = []
    for inv in INVARIANTS:
        if inv.needs_quiet and not quiet:
            continue
        rows = session.execute(text(inv.sql), params).all()
        results.append(InvariantResult(
            inv.name, inv.rule, passed=not rows, violations=len(rows),
            examples=[f"{r[0]} ({r[1]})" for r in rows[:max_examples]]))
    return results


def in_progress(session: Session, case_ids: Sequence[uuid.UUID] | None = None) -> int:
    """Jobs still queued or running, plus outbox rows not yet handed to RabbitMQ."""
    params = {"scoped": case_ids is not None, "case_ids": list(case_ids or [])}
    return session.execute(text(f"""
        SELECT (SELECT count(*) FROM review_jobs j JOIN cases c ON c.id = j.case_id
                WHERE {_SCOPE} AND j.status IN ('queued', 'running'))
             + (SELECT count(*) FROM outbox_events o JOIN cases c ON c.id = (o.payload->>'case_id')::uuid
                WHERE {_SCOPE} AND o.published_at IS NULL)"""), params).scalar_one()

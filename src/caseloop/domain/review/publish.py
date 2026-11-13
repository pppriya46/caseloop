"""Publish (DESIGN.md, transaction D): the core correctness logic.

One transaction. Lock the case row, then the job row (always in that order, so
publish, upload and approve cannot deadlock). Then exactly one of:

1. The job is already final        -> this attempt is "superseded" (duplicate processing).
2. The case moved to a newer version -> attempt and job are "outdated".
3. Otherwise                        -> the staged output becomes the current review.

Only (3) changes issues, findings, proposals and the case's current review.
Staged output of an attempt that does not reach (3) is never visible.

Rules applied in (3):
- Check results: one per checklist item (clear / issue / not_checked /
  not_applicable); missing means not_checked; a staged
  finding turns any result into "issue" (the safer side wins); "issue" with no
  finding has nothing to show, so it counts as not_checked.
- Findings with the same issue key are one issue; their evidence is merged.
- An open issue not found again is resolved ONLY if its item is "clear".
- Proposals: an active proposal is re-affirmed when this review found its issue
  again (so it stays approvable); proposals of resolved issues are withdrawn;
  approved/rejected proposals are a human decision and are left alone.
- The case needs a human if any required item is not_checked.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from enum import StrEnum

from pydantic import ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from caseloop.core.schemas import CheckResult, StagedFinding, StagedProposal
from caseloop.db.models import (
    JOB_FINAL,
    AttemptStatus,
    Case,
    CaseIssue,
    CaseStatus,
    CaseVersion,
    EventType,
    Finding,
    IssueStatus,
    JobStatus,
    ProposalStatus,
    ReviewAttempt,
    ReviewJob,
    TaskProposal,
)
from caseloop.domain.checklist import ChecklistDef, checklist_from_db
from caseloop.domain.errors import NotFound, Stale
from caseloop.domain.events import add_event
from caseloop.domain.review.issues import issue_key


class Outcome(StrEnum):
    PUBLISHED = "published"
    OUTDATED = "outdated"
    SUPERSEDED = "superseded"


@dataclass
class PublishResult:
    outcome: Outcome
    attempt_id: uuid.UUID
    case_id: uuid.UUID
    case_version: int
    results: dict[str, str] = field(default_factory=dict)
    opened: list[str] = field(default_factory=list)  # checklist items
    reopened: list[str] = field(default_factory=list)
    resolved: list[str] = field(default_factory=list)
    still_open: list[str] = field(default_factory=list)
    needs_human: bool = False


def _locked(session: Session, model, *where):
    return session.scalars(
        select(model).where(*where).with_for_update().execution_options(populate_existing=True)
    ).one()


def publish_attempt(session: Session, attempt_id: uuid.UUID) -> PublishResult:
    try:
        result = _publish(session, attempt_id)
        session.commit()
        return result
    except BaseException:
        session.rollback()
        raise


def _publish(session: Session, attempt_id: uuid.UUID) -> PublishResult:
    attempt = session.get(ReviewAttempt, attempt_id)
    if attempt is None:
        raise NotFound(f"attempt {attempt_id} not found")
    job = session.get(ReviewJob, attempt.job_id)

    # D.1: lock case, then job. Re-read the attempt after the locks: other
    # attempts of this job only change state while holding the job lock.
    case = _locked(session, Case, Case.id == job.case_id)
    job = _locked(session, ReviewJob, ReviewJob.id == job.id)
    session.refresh(attempt)
    base = dict(attempt_id=attempt.id, case_id=case.id, case_version=job.case_version)

    # D.2: duplicate processing.
    if job.status in JOB_FINAL:
        if job.published_attempt_id == attempt.id:  # publish called twice for the same attempt
            return PublishResult(Outcome.PUBLISHED, **base)
        if attempt.status in (AttemptStatus.RUNNING, AttemptStatus.ABANDONED):
            attempt.status = AttemptStatus.SUPERSEDED
            attempt.finished_at = func.now()
        return PublishResult(Outcome.SUPERSEDED, **base)
    if attempt.status != AttemptStatus.RUNNING:
        raise Stale(f"attempt {attempt.id} is {attempt.status} and cannot publish")

    # D.3: the case moved on while this review ran.
    if case.current_version != job.case_version:
        attempt.status = AttemptStatus.OUTDATED
        job.status = JobStatus.OUTDATED
        attempt.finished_at = job.finished_at = func.now()
        add_event(session, case.id, EventType.REVIEW_OUTDATED, case_version=job.case_version,
                  review_id=attempt.id,
                  payload={"case_version_now": case.current_version, "attempt_no": attempt.attempt_no})
        return PublishResult(Outcome.OUTDATED, **base)

    # D.4: publish.
    cv = session.get(CaseVersion, (case.id, job.case_version))
    checklist = checklist_from_db(session, cv.checklist_version)
    result = PublishResult(Outcome.PUBLISHED, **base)

    groups, ignored = _group_findings(checklist, attempt.staged_findings)
    results = _effective_results(checklist, attempt.check_results, groups)
    result.results = {k: str(v) for k, v in results.items()}

    issues = {i.issue_key: i for i in session.scalars(
        select(CaseIssue).where(CaseIssue.case_id == case.id))}
    found_issue_ids: dict[str, CaseIssue] = {}  # checklist_item -> issue found in this review

    for key, findings in groups.items():
        first = findings[0]
        issue = issues.get(key)
        if issue is None:
            issue = CaseIssue(
                id=uuid.uuid4(), case_id=case.id, issue_key=key,
                checklist_item=first.checklist_item, issue_type=first.issue_type,
                field=first.field, subject=first.subject, status=IssueStatus.OPEN,
                first_seen_review_id=attempt.id, last_seen_review_id=attempt.id,
            )
            session.add(issue)
            session.flush()
            result.opened.append(issue.checklist_item)
            _issue_event(session, EventType.ISSUE_OPENED, case, job, attempt, issue, first.summary)
        else:
            if issue.status == IssueStatus.RESOLVED:
                issue.status = IssueStatus.OPEN
                issue.resolved_review_id = None
                result.reopened.append(issue.checklist_item)
                _issue_event(session, EventType.ISSUE_REOPENED, case, job, attempt, issue,
                             first.summary)
            else:
                result.still_open.append(issue.checklist_item)
            issue.last_seen_review_id = attempt.id
        found_issue_ids[issue.checklist_item] = issue
        session.add(Finding(
            review_id=attempt.id, issue_id=issue.id, summary=first.summary,
            uncertain=all(f.uncertain for f in findings),
            evidence=_merge_evidence(findings),
        ))

    # Resolution rule.
    resolved_ids = set()
    for issue in issues.values():
        if issue.status != IssueStatus.OPEN or issue.issue_key in groups:
            continue
        if results.get(issue.checklist_item) == CheckResult.CLEAR:
            issue.status = IssueStatus.RESOLVED
            issue.resolved_review_id = attempt.id
            resolved_ids.add(issue.id)
            result.resolved.append(issue.checklist_item)
            _issue_event(session, EventType.ISSUE_RESOLVED, case, job, attempt, issue,
                         None, check=attempt.check_results.get(issue.checklist_item))
        else:
            result.still_open.append(issue.checklist_item)

    _apply_proposals(session, case, job, attempt, found_issue_ids, resolved_ids)

    # Other attempts of this job that are still running can never publish now.
    session.execute(
        update(ReviewAttempt)
        .where(ReviewAttempt.job_id == job.id, ReviewAttempt.id != attempt.id,
               ReviewAttempt.status == AttemptStatus.RUNNING)
        .values(status=AttemptStatus.ABANDONED, finished_at=func.now())
    )

    attempt.check_results = _final_check_results(attempt.check_results, results)
    attempt.status = AttemptStatus.PUBLISHED
    attempt.finished_at = job.finished_at = func.now()
    job.status = JobStatus.PUBLISHED
    job.published_attempt_id = attempt.id
    case.current_review_id = attempt.id

    required = {i.id for i in checklist.items if i.required}
    result.needs_human = any(results[i] == CheckResult.NOT_CHECKED for i in required)
    new_status = CaseStatus.NEEDS_HUMAN if result.needs_human else CaseStatus.OPEN
    if new_status == CaseStatus.NEEDS_HUMAN and case.status != CaseStatus.NEEDS_HUMAN:
        add_event(session, case.id, EventType.CASE_NEEDS_HUMAN, case_version=job.case_version,
                  review_id=attempt.id,
                  payload={"not_checked": sorted(i for i in required
                                                 if results[i] == CheckResult.NOT_CHECKED)})
    case.status = new_status

    add_event(session, case.id, EventType.REVIEW_PUBLISHED, case_version=job.case_version,
              review_id=attempt.id, payload={
                  "attempt_no": attempt.attempt_no,
                  "results": result.results,
                  "opened": result.opened, "reopened": result.reopened,
                  "resolved": result.resolved, "still_open": sorted(set(result.still_open)),
                  "ignored_findings": ignored,
              })
    session.flush()
    return result


def _group_findings(checklist: ChecklistDef, staged: list[dict]):
    """Valid staged findings grouped by issue key. Invalid ones are counted, not published."""
    groups: dict[str, list[StagedFinding]] = defaultdict(list)
    ignored = 0
    items = {i.id: i for i in checklist.items}
    for raw in staged:
        try:
            f = StagedFinding.model_validate(raw)
        except ValidationError:
            ignored += 1
            continue
        item = items.get(f.checklist_item)
        if item is None or (f.issue_type, f.field) != (item.issue_type, item.field):
            ignored += 1  # the tools refuse these; this is a second line of defence
            continue
        groups[issue_key(f.checklist_item, f.issue_type, f.field, f.subject)].append(f)
    return dict(groups), ignored


def _effective_results(checklist: ChecklistDef, staged: dict, groups: dict) -> dict[str, CheckResult]:
    flagged = {fs[0].checklist_item for fs in groups.values()}
    results = {}
    for item in checklist.items:
        raw = (staged.get(item.id) or {}).get("result", CheckResult.NOT_CHECKED)
        try:
            r = CheckResult(raw)
        except ValueError:
            r = CheckResult.NOT_CHECKED
        if item.id in flagged:
            r = CheckResult.ISSUE  # a finding wins over "clear"
        elif r == CheckResult.ISSUE:
            r = CheckResult.NOT_CHECKED  # "issue" with nothing to show
        results[item.id] = r
    return results


def _final_check_results(staged: dict, results: dict[str, CheckResult]) -> dict:
    final = {}
    for item_id, r in results.items():
        entry = dict(staged.get(item_id) or {"note": None, "source": "none"})
        if entry.get("result") not in (None, str(r)):
            entry["adjusted_from"] = entry["result"]
        entry["result"] = str(r)
        final[item_id] = entry
    return final


def _merge_evidence(findings: list[StagedFinding]) -> list[dict]:
    seen, merged = set(), []
    for f in findings:
        for e in f.evidence:
            k = (e.document_version_id, e.page, e.quote)
            if k not in seen:
                seen.add(k)
                merged.append(e.model_dump(mode="json"))
    return merged


def _issue_event(session, event_type, case, job, attempt, issue, summary, check=None):
    payload = {"checklist_item": issue.checklist_item, "issue_type": issue.issue_type,
               "field": issue.field}
    if summary:
        payload["summary"] = summary
    if check is not None:
        payload["check"] = check
    add_event(session, case.id, event_type, case_version=job.case_version,
              review_id=attempt.id, issue_id=issue.id, payload=payload)


def _apply_proposals(session, case, job, attempt, found: dict[str, CaseIssue], resolved_ids: set):
    staged_text: dict[str, str] = {}
    for raw in attempt.staged_proposals:
        try:
            p = StagedProposal.model_validate(raw)
        except ValidationError:
            continue
        staged_text.setdefault(p.checklist_item, p.text)  # first proposal per item wins

    live = {p.issue_id: p for p in session.scalars(
        select(TaskProposal).where(TaskProposal.case_id == case.id,
                                   TaskProposal.status != ProposalStatus.WITHDRAWN))}

    for item_id, issue in found.items():
        existing = live.get(issue.id)
        if existing is None:
            if item_id in staged_text:
                proposal = TaskProposal(
                    id=uuid.uuid4(), case_id=case.id, issue_id=issue.id,
                    text=staged_text[item_id], status=ProposalStatus.ACTIVE,
                    created_review_id=attempt.id, last_affirmed_review_id=attempt.id,
                )
                session.add(proposal)
                session.flush()
                add_event(session, case.id, EventType.TASK_PROPOSED, case_version=job.case_version,
                          review_id=attempt.id, issue_id=issue.id,
                          payload={"proposal_id": str(proposal.id), "text": proposal.text})
        elif existing.status == ProposalStatus.ACTIVE:
            existing.last_affirmed_review_id = attempt.id

    for issue_id in resolved_ids:
        p = live.get(issue_id)
        if p is not None and p.status == ProposalStatus.ACTIVE:
            p.status = ProposalStatus.WITHDRAWN
            add_event(session, case.id, EventType.TASK_WITHDRAWN, case_version=job.case_version,
                      review_id=attempt.id, issue_id=issue_id,
                      payload={"proposal_id": str(p.id), "reason": "issue resolved"})

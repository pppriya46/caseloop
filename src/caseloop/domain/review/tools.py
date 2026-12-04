"""The 8 agent tools (DESIGN.md, "Agent tools"), as plain functions.

The MCP server (apps/mcp) is a thin wrapper around these. Each function takes a
session and an attempt id that the caller has already authenticated (from the
signed token), and returns plain JSON-able data.

Read tools:  get_case_snapshot, get_checklist, list_documents, read_document,
             get_previous_findings
Write tools: stage_finding, propose_task, record_check
             (staged on the attempt; nothing is visible until publish)

There is deliberately no tool that approves, rejects, publishes or touches
another case.

Wrong calls raise ToolInputError with a message written for the model, so it
can correct itself. A quote that is not on the cited page is rejected and
counted in review_attempts.rejected_quotes.
"""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from caseloop.core.schemas import CheckResult, Evidence, StagedFinding, StagedProposal
from caseloop.db.models import Case, CaseIssue, DocumentVersion, Finding
from caseloop.domain.review.attempts import check_entry
from caseloop.domain.review.issues import quote_on_page
from caseloop.domain.review.scope import AttemptScope, ToolInputError, load_scope

MAX_EVIDENCE = 5

# ------------------------------------------------------------------ read tools


def _documents(scope: AttemptScope) -> list[dict]:
    return [
        {"ref": ref, "doc_type": d.doc_type, "filename": d.filename,
         "page_count": d.page_count, "readable": d.readable}
        for ref, d in scope.refs.items()
    ]


def get_case_snapshot(session: Session, attempt_id: uuid.UUID) -> dict:
    """The form, the documents, and which checklist items this review must decide."""
    scope = load_scope(session, attempt_id)
    snap = scope.snapshot
    items = {i.id: i for i in snap.checklist.items}
    return {
        "case_version": snap.version,
        "application_fields": snap.application_fields,
        "documents": _documents(scope),
        "items_to_check": [
            {"checklist_item": i, "field": items[i].field, "description": items[i].description,
             "compare_doc_types": items[i].compare_doc_types, "guidance": items[i].guidance}
            for i in scope.agent_items
        ],
        "already_decided": {
            k: {"result": v["result"], "note": v.get("note")}
            for k, v in scope.attempt.check_results.items() if v.get("source") == "rule"
        },
    }


def get_checklist(session: Session, attempt_id: uuid.UUID) -> dict:
    checklist = load_scope(session, attempt_id).snapshot.checklist
    return {
        "version": checklist.version,
        "title": checklist.title,
        "fields": [f.model_dump() for f in checklist.fields],
        "items": [i.model_dump(mode="json", exclude_defaults=True) for i in checklist.items],
    }


def list_documents(session: Session, attempt_id: uuid.UUID) -> dict:
    return {"documents": _documents(load_scope(session, attempt_id))}


def _doc(scope: AttemptScope, ref: str):
    doc = scope.refs.get(ref)
    if doc is None:
        raise ToolInputError(f"Unknown document ref {ref!r}. Valid refs: {sorted(scope.refs)}")
    return doc


def _pages(session: Session, document_id: uuid.UUID) -> list[dict]:
    return session.scalar(select(DocumentVersion.pages).where(DocumentVersion.id == document_id))


def read_document(session: Session, attempt_id: uuid.UUID, ref: str, page: int | None = None) -> dict:
    """Text of one document, all pages or one page (1-based)."""
    scope = load_scope(session, attempt_id)
    doc = _doc(scope, ref)
    if not doc.readable:
        raise ToolInputError(f"{ref} ({doc.filename}) has no readable text ({doc.extract_status}).")
    pages = _pages(session, doc.id)
    if page is not None:
        if not 1 <= page <= len(pages):
            raise ToolInputError(f"{ref} has pages 1 to {len(pages)}; there is no page {page}.")
        pages = [pages[page - 1]]
    return {"ref": ref, "doc_type": doc.doc_type, "filename": doc.filename, "pages": pages}


def get_previous_findings(session: Session, attempt_id: uuid.UUID) -> dict:
    """Issues from earlier reviews of this case, with what the last review said about each."""
    scope = load_scope(session, attempt_id)
    current_review = session.scalar(select(Case.current_review_id).where(Case.id == scope.case_id))
    out = []
    issues = session.scalars(select(CaseIssue).where(CaseIssue.case_id == scope.case_id)
                             .order_by(CaseIssue.created_at))
    for issue in issues:
        last = session.scalars(select(Finding).where(Finding.issue_id == issue.id)
                               .order_by(Finding.created_at.desc()).limit(1)).first()
        evidence = []
        for e in (last.evidence if last else []):
            ref = scope.ref_of(uuid.UUID(e["document_version_id"]))
            evidence.append({"ref": ref or "(document not in this version)",
                             "page": e["page"], "quote": e["quote"]})
        out.append({
            "checklist_item": issue.checklist_item, "issue_type": issue.issue_type,
            "field": issue.field, "status": issue.status,
            "found_in_current_review": issue.last_seen_review_id == current_review,
            "last_summary": last.summary if last else None, "last_evidence": evidence,
        })
    return {"issues": out}


# ----------------------------------------------------------------- write tools


def _agent_item(scope: AttemptScope, checklist_item: str):
    if checklist_item not in scope.agent_items:
        raise ToolInputError(
            f"{checklist_item!r} is not one of the items this review must decide. "
            f"Items to check: {scope.agent_items}"
        )
    return scope.snapshot.checklist.item(checklist_item)


def _has_finding(scope: AttemptScope, checklist_item: str) -> bool:
    return any(f.get("checklist_item") == checklist_item for f in scope.attempt.staged_findings)


def _reject_quote(session: Session, scope: AttemptScope, message: str) -> None:
    scope.attempt.rejected_quotes += 1
    session.commit()  # keep the count even though the call fails
    raise ToolInputError(message)


def stage_finding(
    session: Session,
    attempt_id: uuid.UUID,
    checklist_item: str,
    summary: str,
    evidence: list[dict[str, Any]],
    uncertain: bool = False,
) -> dict:
    """Report a conflict for one checklist item, with verbatim quotes as evidence."""
    try:
        scope = load_scope(session, attempt_id, for_write=True)
        item = _agent_item(scope, checklist_item)
        if not evidence:
            raise ToolInputError("Give at least one piece of evidence: a ref, a page and a quote.")
        if len(evidence) > MAX_EVIDENCE:
            raise ToolInputError(f"Give at most {MAX_EVIDENCE} pieces of evidence.")

        checked: list[Evidence] = []
        for n, e in enumerate(evidence, start=1):
            ref, page, quote = e.get("ref"), e.get("page"), e.get("quote")
            doc = _doc(scope, ref)
            if doc.doc_type not in item.compare_doc_types:
                allowed = [r for r, d in scope.refs.items() if d.doc_type in item.compare_doc_types]
                raise ToolInputError(f"Evidence {n}: {ref} is a {doc.doc_type}; {checklist_item} "
                                     f"compares against {allowed}.")
            pages = _pages(session, doc.id)
            if not isinstance(page, int) or not 1 <= page <= len(pages):
                raise ToolInputError(f"Evidence {n}: {ref} has pages 1 to {len(pages)}.")
            if not isinstance(quote, str) or not quote_on_page(
                    quote, pages[page - 1]["text"], ocr=pages[page - 1].get("ocr", False)):
                _reject_quote(session, scope,
                              f"Evidence {n}: that quote is not on {ref} page {page}. Copy the exact "
                              "text from read_document (line breaks and spaces may differ).")
            checked.append(Evidence(document_version_id=doc.id, page=page, quote=quote))

        finding = StagedFinding(checklist_item=item.id, issue_type=item.issue_type,
                                field=item.field, summary=summary, uncertain=uncertain,
                                evidence=checked)
    except ValidationError as exc:
        session.rollback()
        raise ToolInputError(f"Invalid finding: {exc.errors()[0]['msg']}") from None
    except BaseException:
        session.rollback()
        raise

    a = scope.attempt
    a.staged_findings = a.staged_findings + [finding.model_dump(mode="json")]
    a.check_results = a.check_results | {item.id: check_entry(CheckResult.ISSUE, None, "agent")}
    session.commit()
    return {"staged": "finding", "checklist_item": item.id, "evidence": len(checked)}


def propose_task(session: Session, attempt_id: uuid.UUID, checklist_item: str, text: str) -> dict:
    """Suggest a next step for the reviewer about an issue staged in this review."""
    try:
        scope = load_scope(session, attempt_id, for_write=True)
        if not _has_finding(scope, checklist_item):
            raise ToolInputError(f"Stage a finding for {checklist_item!r} before proposing a task.")
        proposal = StagedProposal(checklist_item=checklist_item, text=text)
    except ValidationError as exc:
        session.rollback()
        raise ToolInputError(f"Invalid task: {exc.errors()[0]['msg']}") from None
    except BaseException:
        session.rollback()
        raise
    # One proposal per item: a second call replaces the first.
    a = scope.attempt
    a.staged_proposals = [p for p in a.staged_proposals if p.get("checklist_item") != checklist_item] \
        + [proposal.model_dump(mode="json")]
    session.commit()
    return {"staged": "proposal", "checklist_item": checklist_item}


def record_check(
    session: Session, attempt_id: uuid.UUID, checklist_item: str, result: str, note: str | None = None
) -> dict:
    """Record that an item is clear, or could not be checked. Problems go through stage_finding."""
    try:
        scope = load_scope(session, attempt_id, for_write=True)
        _agent_item(scope, checklist_item)
        if result not in (CheckResult.CLEAR, CheckResult.NOT_CHECKED):
            raise ToolInputError("result must be 'clear' or 'not_checked'. "
                                 "To report a problem, use stage_finding.")
        if result == CheckResult.CLEAR and _has_finding(scope, checklist_item):
            raise ToolInputError(f"You staged a finding for {checklist_item!r}, so it is not clear.")
        if note is not None and len(note) > 500:
            raise ToolInputError("note must be at most 500 characters.")
    except BaseException:
        session.rollback()
        raise
    a = scope.attempt
    a.check_results = a.check_results | {checklist_item: check_entry(result, note, "agent")}
    session.commit()
    return {"recorded": checklist_item, "result": result}


READ_TOOLS = (get_case_snapshot, get_checklist, list_documents, read_document, get_previous_findings)
WRITE_TOOLS = (stage_finding, propose_task, record_check)
ALL_TOOLS = {f.__name__: f for f in READ_TOOLS + WRITE_TOOLS}

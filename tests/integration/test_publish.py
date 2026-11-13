"""Publish (transaction D): the demo story plus every way a review can fail to become current."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from caseloop.core.schemas import StagedFinding
from caseloop.db.models import (
    Case,
    CaseEvent,
    CaseIssue,
    Finding,
    ReviewAttempt,
    ReviewJob,
    TaskProposal,
)
from caseloop.domain.errors import Stale
from caseloop.domain.review.attempts import start_attempt
from caseloop.domain.review.publish import Outcome, publish_attempt
from caseloop.domain.services.cases import create_case, upload_documents

from .conftest import ASK_ADDRESS, DEMO_FORM, address_conflict, demo_file, scanned_pdf, stage

MODEL_ITEMS = ["name_match", "dob_match", "address_match", "id_number_match"]


def all_clear(*except_items):
    return {i: "clear" for i in MODEL_ITEMS if i not in except_items}


@pytest.fixture
def v1(seeded, storage, reviewer):
    """Version 1 of the demo case: photo ID + the Denver bank statement."""
    return create_case(seeded, storage, owner_id=reviewer.id, application_fields=DEMO_FORM, files=[
        demo_file("photo_id", "v1_photo_id.pdf"),
        demo_file("bank_statement", "v1_bank_statement.pdf"),
    ])


def review_v1_with_conflict(db, v1):
    a = start_attempt(db, v1.job_id, "w1")
    stage(db, a.attempt_id, findings=[address_conflict(v1.document_ids[1])],
          checks=all_clear("address_match"), proposals=[ASK_ADDRESS])
    return a, publish_attempt(db, a.attempt_id)


def upload(db, storage, reviewer, v1, file):
    return upload_documents(db, storage, case_id=v1.case_id, reviewer_id=reviewer.id, files=[file])


def issue(db, case_id, item="address_match"):
    return db.scalars(select(CaseIssue).where(CaseIssue.case_id == case_id,
                                              CaseIssue.checklist_item == item)).one()


def events(db, case_id):
    return db.scalars(select(CaseEvent.event_type).where(CaseEvent.case_id == case_id)
                      .order_by(CaseEvent.id)).all()


# ---------------------------------------------------------------- the demo


def test_boulder_denver_demo(seeded, storage, reviewer, v1):
    db = seeded

    # Review of version 1: the conflict is flagged with page-level evidence.
    a1 = start_attempt(db, v1.job_id, "w1")
    assert a1.agent_items == MODEL_ITEMS  # deterministic checks already done
    stage(db, a1.attempt_id, findings=[address_conflict(v1.document_ids[1])],
          checks=all_clear("address_match"), proposals=[ASK_ADDRESS])
    r1 = publish_attempt(db, a1.attempt_id)

    assert r1.outcome == Outcome.PUBLISHED and r1.opened == ["address_match"]
    case = db.get(Case, v1.case_id)
    assert case.current_review_id == a1.attempt_id and case.status == "open"
    iss = issue(db, v1.case_id)
    assert (iss.status, iss.issue_type, iss.field) == ("open", "conflict", "address")
    [finding] = db.scalars(select(Finding).where(Finding.issue_id == iss.id)).all()
    assert finding.evidence[0]["page"] == 1 and "Denver" in finding.evidence[0]["quote"]
    proposal = db.scalars(select(TaskProposal).where(TaskProposal.issue_id == iss.id)).one()
    assert proposal.status == "active" and proposal.last_affirmed_review_id == a1.attempt_id

    # The applicant sends a corrected statement: version 2 is reviewed, all clear.
    v2 = upload(db, storage, reviewer, v1, demo_file("bank_statement", "v2_bank_statement_corrected.pdf"))
    a2 = start_attempt(db, v2.job_id, "w1")
    stage(db, a2.attempt_id, checks=all_clear())
    r2 = publish_attempt(db, a2.attempt_id)

    assert r2.outcome == Outcome.PUBLISHED and r2.resolved == ["address_match"]
    db.refresh(iss)
    db.refresh(proposal)
    assert iss.status == "resolved" and iss.resolved_review_id == a2.attempt_id
    assert proposal.status == "withdrawn"
    assert db.get(Case, v1.case_id).current_review_id == a2.attempt_id

    assert events(db, v1.case_id) == [
        "case_created", "document_uploaded", "document_uploaded",
        "issue_opened", "task_proposed", "review_published",
        "document_uploaded",
        "issue_resolved", "task_withdrawn", "review_published",
    ]


# ------------------------------------------------- reviews that must not publish


def test_upload_during_review_marks_it_outdated(seeded, storage, reviewer, v1):
    db = seeded
    a1 = start_attempt(db, v1.job_id, "w1")
    stage(db, a1.attempt_id, findings=[address_conflict(v1.document_ids[1])],
          checks=all_clear("address_match"))
    v2 = upload(db, storage, reviewer, v1, demo_file("bank_statement", "v2_bank_statement_corrected.pdf"))

    r = publish_attempt(db, a1.attempt_id)  # finishes after the upload
    assert r.outcome == Outcome.OUTDATED
    assert db.get(ReviewJob, v1.job_id).status == "outdated"
    assert db.get(ReviewAttempt, a1.attempt_id).status == "outdated"
    assert db.get(Case, v1.case_id).current_review_id is None
    assert db.scalars(select(CaseIssue).where(CaseIssue.case_id == v1.case_id)).all() == []

    a2 = start_attempt(db, v2.job_id, "w1")  # only the newest version can publish
    stage(db, a2.attempt_id, checks=all_clear())
    assert publish_attempt(db, a2.attempt_id).outcome == Outcome.PUBLISHED
    assert "review_outdated" in events(db, v1.case_id)


def test_duplicate_processing_publishes_once(seeded, v1):
    db = seeded
    first = start_attempt(db, v1.job_id, "w1")  # e.g. worker w1 is slow...
    second = start_attempt(db, v1.job_id, "w2")  # ...and the message was delivered again
    assert (first.attempt_no, second.attempt_no) == (1, 2)
    for a in (first, second):
        stage(db, a.attempt_id, findings=[address_conflict(v1.document_ids[1])],
              checks=all_clear("address_match"))

    assert publish_attempt(db, second.attempt_id).outcome == Outcome.PUBLISHED
    assert db.get(ReviewAttempt, first.attempt_id).status == "abandoned"
    assert publish_attempt(db, first.attempt_id).outcome == Outcome.SUPERSEDED
    assert db.get(ReviewAttempt, first.attempt_id).status == "superseded"

    assert db.get(ReviewJob, v1.job_id).published_attempt_id == second.attempt_id
    iss = issue(db, v1.case_id)
    assert len(db.scalars(select(Finding).where(Finding.issue_id == iss.id)).all()) == 1
    assert start_attempt(db, v1.job_id, "w3") is None  # a third delivery is just acknowledged


def test_publishing_the_same_attempt_twice_changes_nothing(seeded, v1):
    db = seeded
    a, r1 = review_v1_with_conflict(db, v1)
    n_events = len(events(db, v1.case_id))
    r2 = publish_attempt(db, a.attempt_id)  # e.g. crash after commit, before ack
    assert (r1.outcome, r2.outcome) == (Outcome.PUBLISHED, Outcome.PUBLISHED)
    assert len(events(db, v1.case_id)) == n_events


def test_failed_attempt_cannot_publish(seeded, v1):
    db = seeded
    a = start_attempt(db, v1.job_id, "w1")
    db.get(ReviewAttempt, a.attempt_id).status = "failed"
    db.commit()
    with pytest.raises(Stale):
        publish_attempt(db, a.attempt_id)


# ------------------------------------------------------------- resolution rule


def test_unreadable_upload_never_resolves_and_needs_human(seeded, storage, reviewer, v1):
    db = seeded
    a1, _ = review_v1_with_conflict(db, v1)
    v2 = upload(db, storage, reviewer, v1, scanned_pdf("bank_statement"))
    a2 = start_attempt(db, v2.job_id, "w1")
    assert "address_match" not in a2.agent_items  # the rules already know: not_checked
    stage(db, a2.attempt_id, checks=all_clear("address_match", "name_match"))
    r = publish_attempt(db, a2.attempt_id)

    assert r.results["address_match"] == "not_checked" and r.resolved == []
    assert issue(db, v1.case_id).status == "open"
    assert db.get(Case, v1.case_id).status == "needs_human"
    assert "case_needs_human" in events(db, v1.case_id)
    # The proposal was not re-affirmed by this review, so approving it would be stale.
    proposal = db.scalars(select(TaskProposal).where(TaskProposal.case_id == v1.case_id)).one()
    assert proposal.last_affirmed_review_id == a1.attempt_id


def test_agent_saying_nothing_resolves_nothing(seeded, storage, reviewer, v1):
    db = seeded
    review_v1_with_conflict(db, v1)
    v2 = upload(db, storage, reviewer, v1, demo_file("bank_statement", "v2_bank_statement_corrected.pdf"))
    a2 = start_attempt(db, v2.job_id, "w1")  # the agent records no checks at all
    r = publish_attempt(db, a2.attempt_id)
    assert r.results["address_match"] == "not_checked"
    assert issue(db, v1.case_id).status == "open"
    assert r.needs_human


def test_resolved_issue_reopens_with_a_new_proposal(seeded, storage, reviewer, v1):
    db = seeded
    review_v1_with_conflict(db, v1)
    v2 = upload(db, storage, reviewer, v1, demo_file("bank_statement", "v2_bank_statement_corrected.pdf"))
    a2 = start_attempt(db, v2.job_id, "w1")
    stage(db, a2.attempt_id, checks=all_clear())
    publish_attempt(db, a2.attempt_id)

    v3 = upload(db, storage, reviewer, v1, demo_file("bank_statement", "v1_bank_statement.pdf"))
    a3 = start_attempt(db, v3.job_id, "w1")
    stage(db, a3.attempt_id, findings=[address_conflict(v3.document_ids[0])],
          checks=all_clear("address_match"), proposals=[ASK_ADDRESS])
    r3 = publish_attempt(db, a3.attempt_id)

    assert r3.reopened == ["address_match"]
    iss = issue(db, v1.case_id)  # still ONE issue row: same key across versions
    assert iss.status == "open" and iss.resolved_review_id is None
    statuses = sorted(p.status for p in db.scalars(
        select(TaskProposal).where(TaskProposal.issue_id == iss.id)))
    assert statuses == ["active", "withdrawn"]


def test_issue_found_again_reaffirms_its_proposal(seeded, storage, reviewer, v1):
    db = seeded
    review_v1_with_conflict(db, v1)
    v2 = upload(db, storage, reviewer, v1, demo_file("other", "v1_photo_id.pdf"))  # unrelated file
    a2 = start_attempt(db, v2.job_id, "w1")
    stage(db, a2.attempt_id, findings=[address_conflict(v1.document_ids[1])],
          checks=all_clear("address_match"))  # no new proposal staged
    r = publish_attempt(db, a2.attempt_id)
    assert r.still_open == ["address_match"]
    [proposal] = db.scalars(select(TaskProposal).where(TaskProposal.case_id == v1.case_id)).all()
    assert proposal.status == "active" and proposal.last_affirmed_review_id == a2.attempt_id


# ------------------------------------------------------------- check results


def test_finding_wins_over_clear_and_bare_issue_is_not_checked(seeded, v1):
    db = seeded
    a = start_attempt(db, v1.job_id, "w1")
    stage(db, a.attempt_id, findings=[address_conflict(v1.document_ids[1])],
          checks=all_clear() | {"dob_match": "issue"})  # address "clear" + finding; dob "issue", no finding
    r = publish_attempt(db, a.attempt_id)
    assert r.results["address_match"] == "issue"
    assert r.results["dob_match"] == "not_checked"
    stored = db.get(ReviewAttempt, a.attempt_id).check_results
    assert stored["address_match"]["adjusted_from"] == "clear"


def test_findings_that_do_not_match_the_checklist_are_ignored(seeded, v1):
    db = seeded
    a = start_attempt(db, v1.job_id, "w1")
    bogus = StagedFinding(checklist_item="address_match", issue_type="conflict",
                          field="full_name", summary="wrong field for this item")
    stage(db, a.attempt_id, findings=[bogus], checks=all_clear())
    r = publish_attempt(db, a.attempt_id)
    assert r.opened == [] and r.results["address_match"] == "clear"
    published = db.scalars(select(CaseEvent).where(CaseEvent.case_id == v1.case_id,
                                                   CaseEvent.event_type == "review_published")).one()
    assert published.payload["ignored_findings"] == 1


def test_two_findings_for_one_issue_merge_evidence(seeded, v1):
    db = seeded
    a = start_attempt(db, v1.job_id, "w1")
    f1 = address_conflict(v1.document_ids[1])
    f2 = f1.model_copy(update={"evidence": [f1.evidence[0].model_copy(update={"page": 2})]})
    stage(db, a.attempt_id, findings=[f1, f2, f1], checks=all_clear("address_match"))
    publish_attempt(db, a.attempt_id)
    [finding] = db.scalars(select(Finding).where(Finding.review_id == a.attempt_id)).all()
    assert [e["page"] for e in finding.evidence] == [1, 2]


def test_missing_document_makes_comparison_not_applicable(seeded, storage, reviewer):
    db = seeded
    s = create_case(db, storage, owner_id=reviewer.id, application_fields=DEMO_FORM,
                    files=[demo_file("photo_id", "v1_photo_id.pdf")])  # no proof of address
    a = start_attempt(db, s.job_id, "w1")
    assert "address_match" not in a.agent_items
    stage(db, a.attempt_id, checks=all_clear("address_match"))
    r = publish_attempt(db, a.attempt_id)
    assert r.results["address_match"] == "not_applicable"
    assert r.results["doc_proof_of_address"] == "issue" and r.opened == ["doc_proof_of_address"]
    assert not r.needs_human  # nothing was left unchecked; a document is simply missing

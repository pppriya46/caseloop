"""A whole review with the FakeModel: start -> agent loop through the tools -> publish."""

from __future__ import annotations

import asyncio
import contextlib

from sqlalchemy import select

from caseloop.agent.fake import FakeModel
from caseloop.db.models import Case, CaseIssue, ReviewAttempt, TaskProposal
from caseloop.apps.worker.review import direct_tools, review_job
from caseloop.domain.services.cases import create_case, upload_documents

from .conftest import DEMO_FORM, demo_file


def review(db, job_id):
    scope = lambda: contextlib.nullcontext(db)  # noqa: E731  (the test's rolled-back session)
    return asyncio.run(review_job(job_id, session_scope=scope, model=FakeModel(),
                                  tool_caller_for=direct_tools(scope)))


def test_demo_with_the_fake_model(seeded, storage, reviewer):
    db = seeded
    v1 = create_case(db, storage, owner_id=reviewer.id, application_fields=DEMO_FORM, files=[
        demo_file("photo_id", "v1_photo_id.pdf"),
        demo_file("bank_statement", "v1_bank_statement.pdf"),
    ])
    r1 = review(db, v1.job_id)

    assert r1.publish.outcome == "published" and r1.run.status == "completed"
    # Only the real conflict; the harmless differences (case, middle name, date format,
    # dashes, St./Street on the ID) are not flagged.
    assert r1.publish.opened == ["address_match"]
    assert {k for k, v in r1.publish.results.items() if v != "clear"} == {"address_match"}
    assert r1.run.tool_calls <= 12
    attempt = db.get(ReviewAttempt, r1.attempt_id)
    assert attempt.model_id == "fake-rules-v1" and attempt.tool_calls == r1.run.tool_calls
    assert attempt.rejected_quotes == 0
    proposal = db.scalars(select(TaskProposal).where(TaskProposal.case_id == v1.case_id)).one()
    assert "address" in proposal.text

    v2 = upload_documents(db, storage, case_id=v1.case_id, reviewer_id=reviewer.id,
                          files=[demo_file("bank_statement", "v2_bank_statement_corrected.pdf")])
    r2 = review(db, v2.job_id)
    assert r2.publish.resolved == ["address_match"]
    assert set(r2.publish.results.values()) == {"clear"}
    issue = db.scalars(select(CaseIssue).where(CaseIssue.case_id == v1.case_id)).one()
    assert issue.status == "resolved"
    assert db.get(Case, v1.case_id).status == "open"

    assert review(db, v2.job_id).skipped  # a duplicate message does nothing


def test_matches_the_answer_key(seeded, storage, reviewer):
    """The fake model's results equal data/demo's answer key at both steps."""
    import json

    from .conftest import DEMO

    key = json.loads((DEMO / "answer_key.json").read_text())
    case = json.loads((DEMO / "case.json").read_text())
    db, case_id = seeded, None
    for step, expected in zip(case["steps"], key["steps"], strict=True):
        files = [demo_file(u["doc_type"], u["file"].removeprefix("docs/")) for u in step["uploads"]]
        if case_id is None:
            s = create_case(db, storage, owner_id=reviewer.id,
                            application_fields=case["application_fields"], files=files)
            case_id = s.case_id
        else:
            s = upload_documents(db, storage, case_id=case_id, reviewer_id=reviewer.id, files=files)
        r = review(db, s.job_id)
        assert r.publish.results == expected["checks"], f"step {step['step']}"
        assert r.publish.resolved == expected["resolved"]


def test_model_failure_writes_replay_and_publishes_nothing(seeded, storage, reviewer, tmp_path):
    """Gemini (stubbed) answers once, then the API fails for good: the replay file
    records the partial run, the attempt is failed (retry), and nothing is published."""
    import json

    from google.genai import errors

    from caseloop.agent.gemini import GeminiModel
    from caseloop.db.models import ReviewJob

    from ..unit.test_gemini import StubClient, call_part, reply

    db = seeded
    v1 = create_case(db, storage, owner_id=reviewer.id, application_fields=DEMO_FORM, files=[
        demo_file("photo_id", "v1_photo_id.pdf"),
        demo_file("bank_statement", "v1_bank_statement.pdf"),
    ])
    down = errors.ServerError(503, {"error": {"code": 503, "status": "UNAVAILABLE"}})
    model = GeminiModel("gemini-test-flash", backoff_base_s=0.0, max_retries=1,
                        client=StubClient([reply(call_part("get_case_snapshot", {})), down, down]))
    scope = lambda: contextlib.nullcontext(db)  # noqa: E731
    report = asyncio.run(review_job(v1.job_id, session_scope=scope, model=model,
                                    tool_caller_for=direct_tools(scope), replay_dir=str(tmp_path)))

    assert report.publish is None and "503" in report.error
    assert report.failure.outcome == "retry" and report.failure.failed_attempts == 1
    attempt = db.get(ReviewAttempt, report.attempt_id)
    assert (attempt.status, attempt.error_category) == ("failed", "model")
    assert attempt.model_calls == 1  # usage is recorded for failed attempts too
    job = db.get(ReviewJob, v1.job_id)
    assert job.status == "queued" and job.published_attempt_id is None

    [replay] = tmp_path.glob("*.jsonl")
    lines = [json.loads(line) for line in replay.read_text().splitlines()]
    assert lines[1]["tool"] == "get_case_snapshot" and lines[1]["ok"] is True
    assert lines[-1]["status"] == "error" and lines[-1]["model_calls"] == 1


def test_unwritable_replay_folder_does_not_lose_the_review(seeded, storage, reviewer, tmp_path):
    """Found on the GCP VM: the replay folder was not writable, so every finished review
    crashed before publishing and was retried without end."""
    db = seeded
    v1 = create_case(db, storage, owner_id=reviewer.id, application_fields=DEMO_FORM, files=[
        demo_file("photo_id", "v1_photo_id.pdf"),
        demo_file("bank_statement", "v1_bank_statement.pdf"),
    ])
    blocked = tmp_path / "a_file_not_a_folder"
    blocked.write_text("")
    scope = lambda: contextlib.nullcontext(db)  # noqa: E731
    report = asyncio.run(review_job(v1.job_id, session_scope=scope, model=FakeModel(),
                                    tool_caller_for=direct_tools(scope), replay_dir=str(blocked)))
    assert report.failure is None
    assert report.publish.outcome == "published" and report.publish.opened == ["address_match"]


def test_a_job_that_keeps_crashing_is_given_up(seeded, storage, reviewer):
    """Crashed attempts are not counted as failures, so the number of starts is capped:
    the 10th start still runs normally, the 11th gives up without calling the model."""
    from caseloop.db.models import ReviewJob
    from caseloop.domain.review.attempts import start_attempt
    from caseloop.domain.review.failures import MAX_ATTEMPTS

    db = seeded
    files = lambda: [demo_file("photo_id", "v1_photo_id.pdf"),  # noqa: E731
                     demo_file("bank_statement", "v1_bank_statement.pdf")]
    ok, stuck = (create_case(db, storage, owner_id=reviewer.id, application_fields=DEMO_FORM,
                             files=files()) for _ in range(2))
    for _ in range(MAX_ATTEMPTS - 1):  # started, then the worker crashed
        start_attempt(db, ok.job_id, "crashed")
    assert review(db, ok.job_id).publish.outcome == "published"

    for _ in range(MAX_ATTEMPTS):
        start_attempt(db, stuck.job_id, "crashed")
    report = review(db, stuck.job_id)
    assert report.failure.outcome == "dead" and report.run.model_calls == 0
    assert db.get(ReviewJob, stuck.job_id).status == "dead"
    assert db.get(Case, stuck.case_id).status == "needs_human"
    left = db.scalars(select(ReviewAttempt).where(ReviewAttempt.job_id == stuck.job_id,
                                                  ReviewAttempt.status == "running")).all()
    assert left == []
    assert review(db, stuck.job_id).skipped  # a redelivered message does nothing

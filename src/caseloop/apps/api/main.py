"""The REST API (transactions A, B, E, F) with the MCP tools mounted at /mcp.

Run locally:
    uv run uvicorn caseloop.apps.api.main:app --reload

Reviewers authenticate with "Authorization: Bearer <token>" (create one with
scripts/seed_reviewer.py). Every case endpoint checks that the reviewer owns
the case. /mcp uses a different token: the per-attempt token the worker sends.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from caseloop.agent.model import ModelClient, build_model
from caseloop.apps.mcp.server import build_mcp_server, mcp_asgi_app, mcp_lifespan
from caseloop.apps.worker.review import direct_tools, review_job
from caseloop.core import config
from caseloop.core.schemas import (
    ApprovalOut,
    CaseCreated,
    CaseDetail,
    CaseSummary,
    EventOut,
)
from caseloop.core.storage import Storage, make_storage
from caseloop.db.models import Reviewer
from caseloop.domain import errors
from caseloop.domain.checklist import DEFAULT_VERSION, checklist_from_db, seed_checklists
from caseloop.domain.documents.ingest import MAX_FILE_BYTES, IncomingFile
from caseloop.domain.services import cases, tasks, views
from caseloop.domain.services.reviewers import reviewer_for_token

SessionScope = Callable[[], AbstractContextManager[Session]]

_STATUS = {
    errors.NotFound: 404,
    errors.Forbidden: 403,
    errors.InvalidInput: 422,
    errors.Stale: 409,
}


def create_app(
    *,
    session_scope: SessionScope | None = None,
    storage: Storage | None = None,
    seed_on_startup: bool = True,
    review_now_enabled: bool | None = None,
    model: ModelClient | None = None,
) -> FastAPI:
    if session_scope is None:
        from caseloop.db.session import SessionLocal

        session_scope = SessionLocal
    storage = storage or make_storage()
    review_now_enabled = config.DEV_REVIEW_NOW if review_now_enabled is None else review_now_enabled
    mcp = build_mcp_server(session_scope)
    _model: list[ModelClient] = [model] if model is not None else []

    def review_model() -> ModelClient:
        # One instance per app, built on first use, so the Gemini budget is shared
        # by every review this process runs (and a missing key fails only review-now).
        if not _model:
            _model.append(build_model(config.MODEL_BACKEND))
        return _model[0]

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        if seed_on_startup:
            with session_scope() as s:
                seed_checklists(s)  # refuses to start if a checklist was edited in place
                s.commit()
        async with mcp_lifespan(mcp):
            yield

    app = FastAPI(title="CaseLoop", version="0.1.0", lifespan=lifespan)
    app.mount("/mcp", mcp_asgi_app(mcp))

    @app.exception_handler(errors.DomainError)
    async def domain_error(request: Request, exc: errors.DomainError):
        status = next((code for cls, code in _STATUS.items() if isinstance(exc, cls)), 400)
        return JSONResponse(status_code=status, content={"detail": str(exc)})

    # ------------------------------------------------------------ dependencies

    def get_session():
        with session_scope() as s:
            yield s

    def current_reviewer(authorization: str | None = Header(default=None),
                         session: Session = Depends(get_session)) -> Reviewer:
        token = (authorization or "").removeprefix("Bearer ").strip()
        reviewer = reviewer_for_token(session, token)
        if reviewer is None:
            raise HTTPException(401, "missing or invalid reviewer token",
                                headers={"WWW-Authenticate": "Bearer"})
        return reviewer

    def read_files(files: list[UploadFile], doc_types: list[str]) -> list[IncomingFile]:
        if len(files) != len(doc_types):
            raise errors.InvalidInput("send one doc_type for each file, in the same order")
        # Read at most one byte over the limit, so a huge upload is refused without
        # being held in memory.
        return [IncomingFile(t, f.filename or "upload.pdf", f.file.read(MAX_FILE_BYTES + 1))
                for f, t in zip(files, doc_types, strict=True)]

    # ------------------------------------------------------------------ routes

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/me")
    def me(reviewer: Reviewer = Depends(current_reviewer)):
        return {"id": reviewer.id, "name": reviewer.name}

    @app.get("/checklists/{version}")
    def get_checklist(version: str, reviewer: Reviewer = Depends(current_reviewer),
                      session: Session = Depends(get_session)):
        try:
            c = checklist_from_db(session, version)
        except LookupError:
            raise errors.NotFound(f"checklist {version!r} not found") from None
        return c.model_dump(mode="json")

    @app.get("/cases", response_model=list[CaseSummary])
    def list_cases(reviewer: Reviewer = Depends(current_reviewer),
                   session: Session = Depends(get_session)):
        return views.list_cases(session, reviewer.id)

    @app.post("/cases", response_model=CaseCreated, status_code=201)
    def create_case(
        application_fields: str = Form(..., description='JSON object, e.g. {"full_name": "..."}'),
        doc_types: list[str] = Form(...),
        files: list[UploadFile] = File(...),
        checklist_version: str = Form(DEFAULT_VERSION),
        reviewer: Reviewer = Depends(current_reviewer),
        session: Session = Depends(get_session),
    ):
        try:
            fields = json.loads(application_fields)
        except json.JSONDecodeError:
            raise errors.InvalidInput("application_fields must be a JSON object") from None
        if not isinstance(fields, dict):
            raise errors.InvalidInput("application_fields must be a JSON object")
        s = cases.create_case(session, storage, owner_id=reviewer.id, application_fields=fields,
                              files=read_files(files, doc_types),
                              checklist_version=checklist_version)
        return CaseCreated(case_id=s.case_id, version=s.version, job_id=s.job_id,
                           document_ids=s.document_ids)

    @app.post("/cases/{case_id}/documents", response_model=CaseCreated, status_code=201)
    def upload_documents(
        case_id: uuid.UUID,
        doc_types: list[str] = Form(...),
        files: list[UploadFile] = File(...),
        reviewer: Reviewer = Depends(current_reviewer),
        session: Session = Depends(get_session),
    ):
        s = cases.upload_documents(session, storage, case_id=case_id, reviewer_id=reviewer.id,
                                   files=read_files(files, doc_types))
        return CaseCreated(case_id=s.case_id, version=s.version, job_id=s.job_id,
                           document_ids=s.document_ids)

    @app.get("/cases/{case_id}", response_model=CaseDetail)
    def get_case(case_id: uuid.UUID, reviewer: Reviewer = Depends(current_reviewer),
                 session: Session = Depends(get_session)):
        return views.case_detail(session, case_id, reviewer.id)

    @app.get("/cases/{case_id}/timeline", response_model=list[EventOut])
    def get_timeline(case_id: uuid.UUID, reviewer: Reviewer = Depends(current_reviewer),
                     session: Session = Depends(get_session)):
        return views.timeline(session, case_id, reviewer.id)

    @app.post("/tasks/{task_id}/approve", response_model=ApprovalOut)
    def approve(task_id: uuid.UUID, reviewer: Reviewer = Depends(current_reviewer),
                session: Session = Depends(get_session)):
        r = tasks.approve_task(session, task_id, reviewer.id)
        return ApprovalOut(approved_task_id=r.approved_task_id, proposal_id=r.proposal_id,
                           created=r.created)

    @app.post("/tasks/{task_id}/reject", status_code=204)
    def reject(task_id: uuid.UUID, reviewer: Reviewer = Depends(current_reviewer),
               session: Session = Depends(get_session)):
        tasks.reject_task(session, task_id, reviewer.id)

    if review_now_enabled:
        @app.post("/cases/{case_id}/review-now", tags=["dev only"])
        def review_now(case_id: uuid.UUID, reviewer: Reviewer = Depends(current_reviewer),
                       session: Session = Depends(get_session)):
            """DEV ONLY: run the review of the current version inside the API, with
            MODEL_BACKEND (fake or gemini). In Phase 3 the outbox relay and workers replace this."""
            job_id = views.current_job_id(session, case_id, reviewer.id)
            session.commit()  # end this request's read before the review runs
            report = asyncio.run(review_job(
                job_id, session_scope=session_scope, model=review_model(),
                tool_caller_for=direct_tools(session_scope), worker_id="api-review-now",
                max_tool_calls=config.MAX_TOOL_CALLS,
                attempt_timeout_s=config.ATTEMPT_TIMEOUT_S, replay_dir=config.REPLAY_DIR,
                redact=tuple(v for v in (config.GEMINI_API_KEY,
                                         config.ATTEMPT_TOKEN_SECRET) if v),
            ))
            if report.failure is not None:
                # The attempt is recorded as failed. There is no retry queue here:
                # press "Run review" again (after 3 failures the job is dead).
                raise HTTPException(502, {"error": report.error,
                                          "outcome": str(report.failure.outcome),
                                          "failed_attempts": report.failure.failed_attempts})
            if report.skipped:
                return {"skipped": True, "reason": "this version was already reviewed"}
            p = report.publish
            return {"skipped": False, "outcome": p.outcome, "case_version": p.case_version,
                    "opened": p.opened, "reopened": p.reopened, "resolved": p.resolved,
                    "needs_human": p.needs_human, "tool_calls": report.run.tool_calls}

    return app


def __getattr__(name: str):
    # `uvicorn caseloop.apps.api.main:app` builds the app on first access, so importing
    # this module (e.g. in tests) does not connect to the real database or storage.
    if name == "app":
        global app
        app = create_app()
        return app
    raise AttributeError(name)

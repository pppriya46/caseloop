"""The REST API (transactions A, B, E, F) with the MCP tools mounted at /mcp.

Run locally:
    uv run uvicorn caseloop.apps.api.main:app --reload

Reviewers sign in with email + password (POST /auth/login) and then send
"Authorization: Bearer <token>"; scripts/seed_reviewer.py creates reviewers and
also prints a long-lived token for scripts. Every case endpoint checks that the reviewer owns
the case. /mcp uses a different token: the per-attempt token the worker sends.
"""

from __future__ import annotations

import contextlib
import json
import time
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from caseloop.agent.drafting import Drafter, build_drafter
from caseloop.agent.model import ModelError
from caseloop.apps.mcp.server import build_mcp_server, mcp_asgi_app, mcp_lifespan
from caseloop.core import config
from caseloop.core.schemas import (
    ApprovalOut,
    DraftOut,
    LoginIn,
    LoginOut,
    RejectIn,
    SystemStats,
    ReviewerOut,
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
from caseloop.domain.services import cases, drafts, stats, tasks, views
from caseloop.domain.services.reviewers import reviewer_for_token, sign_in

SessionScope = Callable[[], AbstractContextManager[Session]]

_STATUS = {
    errors.NotFound: 404,
    errors.Forbidden: 403,
    errors.InvalidInput: 422,
    errors.Stale: 409,
}


class LoginLimiter:
    """Slows down password guessing: after MAX_FAILURES wrong passwords for an email
    within WINDOW_S, that email is blocked until the window passes. In memory, per
    API process (enough for one VM; a shared store would be needed for many)."""

    MAX_FAILURES = 5
    WINDOW_S = 15 * 60

    def __init__(self) -> None:
        self._failures: dict[str, list[float]] = {}

    def _recent(self, key: str) -> list[float]:
        now = time.monotonic()
        recent = [t for t in self._failures.get(key, []) if now - t < self.WINDOW_S]
        self._failures[key] = recent
        return recent

    def blocked(self, key: str) -> bool:
        return len(self._recent(key)) >= self.MAX_FAILURES

    def failed(self, key: str) -> None:
        self._recent(key).append(time.monotonic())

    def reset(self, key: str) -> None:
        self._failures.pop(key, None)


async def queue_depths() -> tuple[list, str | None]:
    """Messages waiting in each queue (passive declare: never creates anything)."""
    import asyncio

    from caseloop.core.queue import Topology, connect
    from caseloop.core.schemas import QueueOut

    topo = Topology()
    try:
        connection = await asyncio.wait_for(connect(config.RABBITMQ_URL), 3)
    except Exception as exc:  # noqa: BLE001 - shown on the page, not fatal
        return [QueueOut(name=n, messages=None) for n in topo.all_queues], f"RabbitMQ unreachable ({type(exc).__name__})"
    async with connection:
        channel = await connection.channel()
        out = []
        for name in topo.all_queues:
            try:
                q = await channel.declare_queue(name, passive=True)
                out.append(QueueOut(name=name, messages=q.declaration_result.message_count))
            except Exception:  # noqa: BLE001 - e.g. not declared yet
                channel = await connection.channel()
                out.append(QueueOut(name=name, messages=None))
        return out, None


def create_app(
    *,
    session_scope: SessionScope | None = None,
    storage: Storage | None = None,
    seed_on_startup: bool = True,
    drafter: Drafter | None = None,
) -> FastAPI:
    if session_scope is None:
        from caseloop.db.session import SessionLocal

        session_scope = SessionLocal
    storage = storage or make_storage()
    drafter = drafter or build_drafter(config.MODEL_BACKEND)
    mcp = build_mcp_server(session_scope)
    limiter = LoginLimiter()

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

    @app.post("/auth/login", response_model=LoginOut)
    def login(body: LoginIn, session: Session = Depends(get_session)):
        """Email + password -> a session token for "Authorization: Bearer <token>"."""
        key = body.email.strip().lower()
        if limiter.blocked(key):
            raise HTTPException(429, "too many failed sign-in attempts; try again in a few minutes")
        result = sign_in(session, body.email, body.password)
        if result is None:
            limiter.failed(key)
            raise HTTPException(401, "wrong email or password")
        limiter.reset(key)
        reviewer, token = result
        return LoginOut(token=token.token, expires_at=token.expires_at,
                        reviewer=ReviewerOut(id=reviewer.id, name=reviewer.name,
                                             email=reviewer.email))

    @app.get("/me", response_model=ReviewerOut)
    def me(reviewer: Reviewer = Depends(current_reviewer)):
        return ReviewerOut(id=reviewer.id, name=reviewer.name, email=reviewer.email)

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

    @app.get("/documents/{document_id}/file", response_class=Response,
             responses={200: {"content": {"application/pdf": {}}}})
    def document_file(document_id: uuid.UUID, reviewer: Reviewer = Depends(current_reviewer),
                      session: Session = Depends(get_session)):
        """The original PDF, for the evidence viewer. Only the case's reviewer may open it."""
        doc = views.owned_document(session, document_id, reviewer.id)
        safe_name = "".join(ch for ch in doc.filename if ch.isalnum() or ch in "._-") or "document.pdf"
        return Response(storage.get(doc.storage_key), media_type="application/pdf", headers={
            "Content-Disposition": f'inline; filename="{safe_name}"',
            "Cache-Control": "private, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        })

    @app.get("/system/stats", response_model=SystemStats)
    async def system_stats(reviewer: Reviewer = Depends(current_reviewer),
                           session: Session = Depends(get_session)):
        """Totals for the "System health" page, plus RabbitMQ queue depths."""
        queues, queue_error = await queue_depths()
        return stats.system_stats(session, reviewer.id).model_copy(
            update={"queues": queues, "queue_error": queue_error})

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
    def reject(task_id: uuid.UUID, body: RejectIn | None = None,
               reviewer: Reviewer = Depends(current_reviewer),
               session: Session = Depends(get_session)):
        """Optional JSON body {"reason": "..."}; it is stored in the case timeline."""
        tasks.reject_task(session, task_id, reviewer.id, reason=body.reason if body else None)

    @app.post("/tasks/{task_id}/draft-message", response_model=DraftOut)
    async def draft_message(task_id: uuid.UUID, reviewer: Reviewer = Depends(current_reviewer),
                            session: Session = Depends(get_session)):
        """Draft a message to the applicant for an APPROVED task. One model call; the
        draft is returned for the reviewer to edit and send. Nothing is stored or sent."""
        facts = await run_in_threadpool(drafts.message_facts, session, task_id, reviewer.id)
        try:
            text = await drafter.draft(facts)
        except ModelError as exc:
            raise HTTPException(502, "The AI could not draft a message right now. "
                                     "Try again in a moment.") from exc
        return DraftOut(text=text, model_id=drafter.model_id)

    return app


def __getattr__(name: str):
    # `uvicorn caseloop.apps.api.main:app` builds the app on first access, so importing
    # this module (e.g. in tests) does not connect to the real database or storage.
    if name == "app":
        global app
        app = create_app()
        return app
    raise AttributeError(name)

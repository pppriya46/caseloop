"""The real path: the agent reaches the tools over HTTP (MCP Streamable HTTP) with its token.

Unlike the other integration tests, this one commits for real, because the MCP
server handles requests on its own database connections. Everything is
truncated afterwards.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket
import threading
import time

import pytest
import uvicorn
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from caseloop.agent.fake import FakeModel
from caseloop.agent.mcp_tools import MCPToolCaller
from caseloop.apps.mcp.server import build_mcp_server, mcp_asgi_app, mcp_lifespan
from caseloop.apps.worker.review import review_job
from caseloop.core.storage import LocalStorage
from caseloop.db.models import Base, Reviewer
from caseloop.domain.checklist import seed_checklists
from caseloop.domain.review.scope import attempt_token
from caseloop.domain.services.cases import create_case

from .conftest import DEMO_FORM, demo_file


@pytest.fixture
def committing_sessions(engine):
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    yield factory
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


@pytest.fixture
def mcp_url(committing_sessions):
    mcp = build_mcp_server(committing_sessions)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        async with mcp_lifespan(mcp):
            yield

    app = FastAPI(lifespan=lifespan)
    app.mount("/mcp", mcp_asgi_app(mcp))

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline, "server did not start"
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}/mcp/"
    server.should_exit = True
    thread.join(5)


def test_review_over_mcp_http(committing_sessions, mcp_url, tmp_path):
    with committing_sessions() as s:
        seed_checklists(s)
        reviewer = Reviewer(name="R", token_hash="mcp-http-test")
        s.add(reviewer)
        s.commit()
        case = create_case(s, LocalStorage(tmp_path), owner_id=reviewer.id,
                           application_fields=DEMO_FORM, files=[
                               demo_file("photo_id", "v1_photo_id.pdf"),
                               demo_file("bank_statement", "v1_bank_statement.pdf"),
                           ])

    report = asyncio.run(review_job(
        case.job_id, session_scope=committing_sessions, model=FakeModel(),
        tool_caller_for=lambda attempt_id: MCPToolCaller(mcp_url, attempt_token(attempt_id)),
    ))
    assert report.publish.outcome == "published"
    assert report.publish.opened == ["address_match"]


def test_requests_without_a_valid_token_are_refused(mcp_url):
    async def call(token):
        async with MCPToolCaller(mcp_url, token) as tools:
            names = [t.name for t in await tools.list_tools()]
            return names, await tools.call("get_case_snapshot", {})

    names, (ok, message) = asyncio.run(call("not-a-token"))
    assert "approve_task" not in names and len(names) == 8  # the agent has no way to approve
    assert not ok and "attempt token" in message


@pytest.mark.parametrize("host, refused", [
    ("localhost:8000", False),
    ("api:8000", False),           # workers in Docker call the API by its service name
    ("evil.example:8000", True),   # DNS-rebinding protection stays on
])
def test_mcp_host_check(committing_sessions, host, refused):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    mcp = build_mcp_server(committing_sessions)
    app = FastAPI(lifespan=lambda app: mcp_lifespan(mcp))
    app.mount("/mcp", mcp_asgi_app(mcp))
    with TestClient(app, base_url=f"http://{host}") as client:
        r = client.post("/mcp/", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                        headers={"Accept": "application/json, text/event-stream"})
    assert (r.status_code == 421) is refused, (host, r.status_code)

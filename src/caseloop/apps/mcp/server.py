"""The MCP server: the 8 agent tools over Streamable HTTP, mounted at /mcp in the API.

Thin by design. For each call it:
1. reads the attempt token from the Authorization header and verifies it;
2. opens a database session;
3. calls the matching function in domain/review/tools.py;
4. turns domain errors into MCP tool errors, which the model sees as text.

The tool descriptions below are what the model reads, so they say exactly how
to use each tool.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Callable
from typing import Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from caseloop.core import config
from caseloop.domain.errors import DomainError
from caseloop.domain.review import tools
from caseloop.domain.review.scope import attempt_from_token

SessionFactory = Callable[[], Session]


class EvidenceArg(BaseModel):
    ref: str = Field(description="Document ref from the snapshot, e.g. 'D2'.")
    page: int = Field(description="1-based page number.")
    quote: str = Field(description="Exact text copied from that page.")


def _attempt_id(ctx: Context) -> uuid.UUID:
    header = (ctx.headers or {}).get("authorization", "")
    return attempt_from_token(header.removeprefix("Bearer ").strip())


def build_mcp_server(session_factory: SessionFactory) -> MCPServer:
    mcp = MCPServer(
        name="caseloop-review",
        instructions="Tools for reviewing one case version. Start with get_case_snapshot.",
    )

    def run(ctx: Context, fn, **kwargs) -> Any:
        try:
            attempt_id = _attempt_id(ctx)
            with session_factory() as session:
                return fn(session, attempt_id, **kwargs)
        except DomainError as exc:
            raise ToolError(str(exc)) from None

    @mcp.tool()
    def get_case_snapshot(ctx: Context) -> dict:
        """Start here. Returns the application form fields, the documents (with refs like D1),
        the checklist items you must decide (items_to_check, with guidance), and the items
        that are already decided."""
        return run(ctx, tools.get_case_snapshot)

    @mcp.tool()
    def get_checklist(ctx: Context) -> dict:
        """The full checklist this case is reviewed against."""
        return run(ctx, tools.get_checklist)

    @mcp.tool()
    def list_documents(ctx: Context) -> dict:
        """The documents in this case version: ref, type, filename, page count, readable."""
        return run(ctx, tools.list_documents)

    @mcp.tool()
    def read_document(ref: str, ctx: Context, page: int | None = None) -> dict:
        """The text of one document, page by page. Give a page number to read only that page."""
        return run(ctx, tools.read_document, ref=ref, page=page)

    @mcp.tool()
    def get_previous_findings(ctx: Context) -> dict:
        """Issues found by earlier reviews of this case, with their last evidence."""
        return run(ctx, tools.get_previous_findings)

    @mcp.tool()
    def stage_finding(checklist_item: str, summary: str, evidence: list[EvidenceArg],
                      ctx: Context, uncertain: bool = False) -> dict:
        """Report that the form and a document disagree for one item in items_to_check.
        Evidence quotes must be copied exactly from read_document; a quote that is not on the
        cited page is rejected. Set uncertain=true if you are not sure."""
        return run(ctx, tools.stage_finding, checklist_item=checklist_item, summary=summary,
                   evidence=[e.model_dump() for e in evidence], uncertain=uncertain)

    @mcp.tool()
    def propose_task(checklist_item: str, text: str, ctx: Context) -> dict:
        """Suggest one next step for the human reviewer about an item you staged a finding for.
        A human decides whether to do it."""
        return run(ctx, tools.propose_task, checklist_item=checklist_item, text=text)

    @mcp.tool()
    def record_check(checklist_item: str, result: Literal["clear", "not_checked"], ctx: Context,
                     note: str | None = None) -> dict:
        """Record that an item in items_to_check is clear (the documents agree with the form),
        or not_checked (you could not decide). Report problems with stage_finding instead."""
        return run(ctx, tools.record_check, checklist_item=checklist_item, result=result,
                   note=note)

    return mcp


def mcp_asgi_app(mcp: MCPServer, allowed_hosts: list[str] | None = None):
    """The ASGI app to mount at /mcp. Stateless JSON responses: one HTTP request per call.

    DNS-rebinding protection stays on: only requests whose Host header is in
    MCP_ALLOWED_HOSTS are served (others get 421). Without this list the MCP
    library trusts only localhost, which breaks workers that reach the API by its
    Docker service name ("api:8000").
    """
    hosts = allowed_hosts if allowed_hosts is not None else config.MCP_ALLOWED_HOSTS
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,
        allowed_origins=[f"http://{h}" for h in hosts],
    )
    return mcp.streamable_http_app(streamable_http_path="/", stateless_http=True,
                                   json_response=True, transport_security=security)


@contextlib.asynccontextmanager
async def mcp_lifespan(mcp: MCPServer):
    """Run inside the API's lifespan, so the MCP session manager is up while the API serves."""
    async with mcp.session_manager.run():
        yield

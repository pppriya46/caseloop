"""ToolCaller over MCP (Streamable HTTP). This is how the worker's agent reaches the tools.

The attempt token goes in the Authorization header of every request. The model
never sees it: it only sees tool names, descriptions and results.
"""

from __future__ import annotations

import json
from typing import Any

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from caseloop.agent.model import ToolSpec


class MCPToolCaller:
    def __init__(self, url: str, attempt_token: str, timeout_s: float = 30.0):
        self._url = url
        self._token = attempt_token
        self._timeout_s = timeout_s

    async def __aenter__(self) -> MCPToolCaller:
        self._http = httpx2.AsyncClient(
            headers={"Authorization": f"Bearer {self._token}"}, timeout=self._timeout_s)
        self._client = Client(streamable_http_client(self._url, http_client=self._http))
        await self._client.__aenter__()
        return self

    async def __aexit__(self, *exc) -> None:
        try:
            await self._client.__aexit__(*exc)
        finally:
            await self._http.aclose()

    async def list_tools(self) -> list[ToolSpec]:
        listed = await self._client.list_tools()
        return [ToolSpec(t.name, t.description or "", t.input_schema) for t in listed.tools]

    async def call(self, name: str, args: dict[str, Any]) -> tuple[bool, Any]:
        result = await self._client.call_tool(name, args)
        text = "".join(getattr(c, "text", "") for c in result.content)
        if result.is_error:
            return False, text.removeprefix(f"Error executing tool {name}: ")
        try:
            return True, json.loads(text)
        except json.JSONDecodeError:
            return True, text

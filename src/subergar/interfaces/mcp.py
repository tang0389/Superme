"""Dynamic FastMCP components backed by the current SQLite capability policy."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_context
from fastmcp.server.middleware import Middleware
from fastmcp.server.providers import Provider
from fastmcp.tools import Tool, ToolResult
from mcp.types import TextContent
from pydantic import PrivateAttr

from subergar.core.api_gateway import APIGateway
from subergar.core.clients import ClientRegistry, client_name, client_version
from subergar.core.errors import HubError
from subergar.core.mcp_manager import MCPManager, tool_identity
from subergar.core.memory import MemoryStore

_STRING = {"type": "string"}
_TAGS = {"type": "array", "items": _STRING, "maxItems": 10}
REMEMBER_SCHEMA = {"type": "object", "required": ["title", "approach", "scope"], "properties": {
    "title": {"type": "string", "description": "Short name of the experience (1-120 chars)."},
    "approach": {"type": "string", "description": "What was done and how (1-4000 chars)."},
    "outcome": {"type": "string", "description": "Result or lesson (up to 4000 chars)."},
    "scope": {"type": "string", "description": "Where it applies: project, task type or 'general' (1-200 chars)."},
    "tags": _TAGS, "verified": {"type": "boolean", "description": "True only when the outcome was observed."},
    "allow_similar": {"type": "boolean", "description": "Create even when entries with a similar title exist."}}}
RECALL_SCHEMA = {"type": "object", "properties": {
    "id": {"type": "string", "description": "Return one full entry by id."},
    "query": {"type": "string", "description": "Keywords (Chinese or English)."},
    "scope": _STRING, "tags": _TAGS,
    "limit": {"type": "integer", "minimum": 1, "maximum": 20, "description": "Headers to return (default 5)."}}}
REMEMBER_DESCRIPTION = ("Save one structured work experience: title, approach, outcome, scope, tags. Returns 'similar' "
                        "entries instead of creating when a close title exists unless allow_similar is true; 'exists' when "
                        "the same content is already saved. Do not paste conversations or long raw text.")
RECALL_DESCRIPTION = ("Find saved work experiences. Give query, scope or tags to get up to 20 headers (title, scope, tags), "
                      "or an id to read one full entry. Keywords are ANDed; separate Chinese words with spaces. "
                      "Memories are only returned through this call.")
MEMORY_FIELDS_ERROR = ("Invalid memory fields: title 1-120, approach 1-4000, outcome up to 4000, scope 1-200 characters, "
                       "tags up to 10 of 32 characters; no raw conversations.")


class GatewayTool(Tool):
    _manager: MCPManager = PrivateAttr()
    _resource_id: str = PrivateAttr()
    _raw_name: str = PrivateAttr()
    _identity: tuple = PrivateAttr()

    def __init__(self, manager: MCPManager, server: dict, tool: dict):
        super().__init__(name=tool["gateway_name"], description=tool["description"],
                         parameters=tool["input_schema"], output_schema=tool["output_schema"])
        self._manager = manager
        self._resource_id = server["id"]
        self._raw_name = tool["name"]
        self._identity = tool_identity(tool)

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        try:
            result = await self._manager.call(self._resource_id, self._raw_name, self._identity, arguments)
        except HubError as exc:
            raise ToolError(exc.message) from None
        return ToolResult.from_mcp_result(result)


class EndpointTool(Tool):
    _gateway: APIGateway = PrivateAttr()
    _resource_id: str = PrivateAttr()
    _endpoint: str = PrivateAttr()

    def __init__(self, gateway: APIGateway, connection: dict, endpoint: dict):
        super().__init__(name=endpoint["gateway_name"],
                         description=endpoint["description"] or f"{endpoint['method']} {endpoint['path']}",
                         parameters=endpoint["input_schema"] or {"type": "object"})
        self._gateway = gateway
        self._resource_id = connection["id"]
        self._endpoint = endpoint["name"]

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        try:
            status, text, body = await self._gateway.invoke(self._resource_id, self._endpoint, arguments)
        except HubError as exc:
            raise ToolError(exc.message) from None
        return ToolResult(content=[TextContent(type="text", text=text)],
                          structured_content={"status": status, "body": body}, is_error=status >= 400)


class MemoryTool(Tool):
    _memory: MemoryStore = PrivateAttr()

    def __init__(self, memory: MemoryStore, name: str):
        remember = name == "memory_remember"
        super().__init__(name=name, description=REMEMBER_DESCRIPTION if remember else RECALL_DESCRIPTION,
                         parameters=REMEMBER_SCHEMA if remember else RECALL_SCHEMA)
        self._memory = memory

    @staticmethod
    def _client_name() -> str | None:
        try:
            info = get_context().session.client_params.client_info
            name = getattr(info, "name", None)
            return name[:64] if isinstance(name, str) and name else None
        except Exception:
            return None

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        started = time.perf_counter()
        fields: dict[str, Any] = {"endpoint": self.name}
        try:
            if self.name == "memory_remember":
                result = await asyncio.to_thread(self._memory.remember, arguments, self._client_name())
            else:
                result = await asyncio.to_thread(self._memory.recall_tool, arguments)
            fields["status"] = result.get("status") or ("entries" if "entries" in result else "entry")
        except HubError as exc:
            fields["error_type"] = exc.code
            raise ToolError(MEMORY_FIELDS_ERROR if exc.code == "validation_error" else exc.message) from None
        finally:
            fields["duration_ms"] = round((time.perf_counter() - started) * 1000, 3)
            try:
                await asyncio.to_thread(self._memory.runtime.log, "memory_tool", **fields)
            except Exception:
                pass
        return ToolResult(content=[TextContent(type="text", text=json.dumps(result, ensure_ascii=False))],
                          structured_content=result)


class GatewayProvider(Provider):
    def __init__(self, manager: MCPManager, gateway: APIGateway, memory: MemoryStore):
        super().__init__()
        self.manager = manager
        self.gateway = gateway
        self.memory = memory

    async def _list_tools(self):
        if not self.manager.runtime.started:
            return []
        exposed = await asyncio.to_thread(self.manager.exposed_tools)
        endpoints = await asyncio.to_thread(self.gateway.exposed_endpoints)
        return [GatewayTool(self.manager, server, tool) for server, tool in exposed] + [
            EndpointTool(self.gateway, connection, endpoint) for connection, endpoint in endpoints] + [
            MemoryTool(self.memory, "memory_remember"), MemoryTool(self.memory, "memory_recall")]

    async def _get_tool(self, name: str, version=None):
        for tool in await self._list_tools():
            if tool.name == name and (version is None or version.matches(tool.version)):
                return tool
        return None


class ClientMiddleware(Middleware):
    """Registers self-reported clients and enforces the per-client enable switch."""

    DISABLED = "Client is disabled in Subergar."

    def __init__(self, registry: ClientRegistry):
        self.registry = registry

    @staticmethod
    def _identity(context) -> tuple[str, str | None]:
        info = None
        try:
            info = context.fastmcp_context.session.client_params.client_info
        except Exception:
            pass
        if info is None:
            try:
                info = context.message.params.client_info
            except Exception:
                info = None
        return client_name(getattr(info, "name", None)), client_version(getattr(info, "version", None))

    async def _touch(self, context, *, call: bool) -> bool:
        name, version = self._identity(context)
        try:
            return await asyncio.to_thread(self.registry.touch, name, version, call=call)
        except Exception:
            return True

    async def on_request(self, context, call_next):
        # Over HTTP `initialize` passes through here; the in-memory transport skips it, and
        # every client follows the handshake with `server/discover` or `tools/list` anyway.
        # tools/list and tools/call are registered by their own hooks below.
        if context.method not in {"tools/call", "tools/list"}:
            await self._touch(context, call=False)
        return await call_next(context)

    async def on_list_tools(self, context, call_next):
        if not await self._touch(context, call=False):
            return []
        return await call_next(context)

    async def on_call_tool(self, context, call_next):
        if not await self._touch(context, call=True):
            raise ToolError(self.DISABLED)
        return await call_next(context)

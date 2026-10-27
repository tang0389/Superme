"""Dynamic FastMCP components backed by the current SQLite capability policy."""

from __future__ import annotations

import asyncio
from typing import Any

from fastmcp.exceptions import ToolError
from fastmcp.server.providers import Provider
from fastmcp.tools import Tool, ToolResult
from mcp.types import TextContent
from pydantic import PrivateAttr

from subergar.core.api_gateway import APIGateway
from subergar.core.errors import HubError
from subergar.core.mcp_manager import MCPManager, tool_identity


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


class GatewayProvider(Provider):
    def __init__(self, manager: MCPManager, gateway: APIGateway):
        super().__init__()
        self.manager = manager
        self.gateway = gateway

    async def _list_tools(self):
        if not self.manager.runtime.started:
            return []
        exposed = await asyncio.to_thread(self.manager.exposed_tools)
        endpoints = await asyncio.to_thread(self.gateway.exposed_endpoints)
        return [GatewayTool(self.manager, server, tool) for server, tool in exposed] + [
            EndpointTool(self.gateway, connection, endpoint) for connection, endpoint in endpoints]

    async def _get_tool(self, name: str, version=None):
        for tool in await self._list_tools():
            if tool.name == name and (version is None or version.matches(tool.version)):
                return tool
        return None

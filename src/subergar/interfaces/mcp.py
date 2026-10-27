"""Dynamic FastMCP components backed by the current SQLite capability policy."""

from __future__ import annotations

import asyncio
from typing import Any

from fastmcp.exceptions import ToolError
from fastmcp.server.providers import Provider
from fastmcp.tools import Tool, ToolResult
from pydantic import PrivateAttr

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


class GatewayProvider(Provider):
    def __init__(self, manager: MCPManager):
        super().__init__()
        self.manager = manager

    async def _list_tools(self):
        if not self.manager.runtime.started:
            return []
        exposed = await asyncio.to_thread(self.manager.exposed_tools)
        return [GatewayTool(self.manager, server, tool) for server, tool in exposed]

    async def _get_tool(self, name: str, version=None):
        for tool in await self._list_tools():
            if tool.name == name and (version is None or version.matches(tool.version)):
                return tool
        return None

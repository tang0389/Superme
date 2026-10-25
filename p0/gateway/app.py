"""Explicit-state FastAPI + FastMCP P0 gateway.

Run through the supervisor's p0/manage.py so dependency caches, temporary files,
and Python bytecode remain inside the workspace.
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import os
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import FastAPI
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .upstream import build_upstream


def workspace_directory(state_dir: Path) -> Path:
    """Reject outside paths, including existing symlinks, before creating state."""
    configured_root = os.environ.get("SUBERGAR_WORKSPACE_ROOT")
    if not configured_root:
        raise ValueError("SUBERGAR_WORKSPACE_ROOT must be explicitly configured")
    root = Path(configured_root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("SUBERGAR_WORKSPACE_ROOT must be a directory")
    resolved = Path(state_dir).resolve()
    if not resolved.is_relative_to(root):
        raise ValueError("state_dir must resolve inside SUBERGAR_WORKSPACE_ROOT")
    resolved.mkdir(parents=True, exist_ok=True)
    if not resolved.resolve(strict=True).is_relative_to(root):
        raise ValueError("state_dir must remain inside SUBERGAR_WORKSPACE_ROOT")
    return resolved


@dataclass
class GatewayState:
    state_dir: Path
    instance_id: str = field(default_factory=lambda: str(uuid4()))
    echo_enabled: bool = True
    value: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    running: bool = False
    starts: int = 0
    stops: int = 0


class EchoVisibility(Middleware):
    """Filter discovery from the same state checked by the echo handler."""

    def __init__(self, state: GatewayState):
        self.state = state

    async def on_list_tools(self, context, call_next):
        tools = await call_next(context)
        async with self.state.lock:
            if self.state.echo_enabled:
                return tools
            return [tool for tool in tools if tool.name != "p0_echo"]


class EchoSetting(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


def create_app(state_dir: Path) -> FastAPI:
    """Build one independent gateway with an explicit workspace-local directory.

    Counter and switch state are shared by HTTP and MCP within this application
    instance. They are intentionally not persisted across process restarts.
    """
    state = GatewayState(state_dir=workspace_directory(state_dir))

    @asynccontextmanager
    async def lifespan(server: FastMCP):
        state.starts += 1
        state.running = True
        try:
            yield
        finally:
            state.running = False
            state.stops += 1

    mcp = FastMCP(
        "Subergar P0 gateway",
        lifespan=lifespan,
        middleware=[EchoVisibility(state)],
        strict_input_validation=True,
    )

    @mcp.tool
    async def p0_identity() -> dict[str, str]:
        """Return the non-secret identity of this gateway instance."""
        return {"instance_id": state.instance_id}

    @mcp.tool
    async def p0_echo(message: str, caller_tag: str) -> dict[str, str]:
        """Echo fields; caller_tag correlates tests and is not trusted identity."""
        async with state.lock:
            if not state.echo_enabled:
                raise ToolError("p0_echo is disabled")
            return {"message": message, "caller_tag": caller_tag}

    @mcp.tool
    async def p0_increment(
        amount: Annotated[int, Field(strict=True, gt=0)] = 1,
    ) -> dict[str, int]:
        """Add a positive integer to the shared, process-local probe counter."""
        # Keep the business invariant even if a future SDK changes coercion.
        if type(amount) is not int or amount <= 0:
            raise ToolError("amount must be a positive integer")
        async with state.lock:
            state.value += amount
            return {"value": state.value}

    upstream, upstream_state = build_upstream()
    mcp.mount(upstream, namespace="fixture")

    # Mount at the root so the transport's own /mcp route is exactly /mcp.
    # The outer FastAPI lifespan must enter the transport lifespan explicitly.
    mcp_http = mcp.http_app(
        path="/mcp",
        transport="streamable-http",
        stateless_http=True,
        json_response=True,
    )
    app = FastAPI(title="Subergar P0 gateway", lifespan=mcp_http.lifespan)
    app.state.gateway = state
    app.state.mcp = mcp
    app.state.upstream_fixture = upstream_state

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "instance_id": state.instance_id}

    @app.put("/api/v1/tools/p0_echo")
    async def set_echo(setting: EchoSetting) -> dict[str, str | bool]:
        async with state.lock:
            state.echo_enabled = setting.enabled
        return {"tool": "p0_echo", "enabled": setting.enabled}

    app.mount("/", mcp_http)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    import uvicorn

    uvicorn.run(create_app(args.state_dir), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()

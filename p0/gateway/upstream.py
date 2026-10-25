"""Controlled FastMCP composition fixture with no external I/O or model calls."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from uuid import uuid4

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError


@dataclass
class UpstreamState:
    instance_id: str = field(default_factory=lambda: str(uuid4()))
    starts: int = 0
    stops: int = 0
    running: bool = False


def build_upstream() -> tuple[FastMCP, UpstreamState]:
    """Return an in-process mounted server and its lifecycle observations."""
    state = UpstreamState()

    @asynccontextmanager
    async def lifespan(server: FastMCP):
        state.starts += 1
        state.running = True
        try:
            yield
        finally:
            state.running = False
            state.stops += 1

    upstream = FastMCP(
        "Subergar controlled upstream fixture",
        lifespan=lifespan,
        strict_input_validation=True,
    )

    @upstream.tool
    async def echo(message: str, caller_tag: str) -> dict[str, str]:
        """Echo request-local fields from the controlled composition fixture."""
        if not state.running:
            raise ToolError("Controlled fixture lifespan is not running")
        await asyncio.sleep(0)
        return {
            "message": message,
            "caller_tag": caller_tag,
            "upstream_instance_id": state.instance_id,
        }

    @upstream.tool
    async def fail() -> dict[str, str]:
        """Return a controlled upstream error for gateway isolation checks."""
        raise ToolError("Controlled upstream failure")

    return upstream, state

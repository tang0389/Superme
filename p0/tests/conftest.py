"""Independent fixtures: real protocol clients; all state stays in the workspace."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import importlib
import inspect
import json
from pathlib import Path
import socket
import sys
import threading
import time

import httpx
import pytest


REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY))


async def invoke(service, method, *args, **kwargs):
    """The frozen service contract allows either sync or async methods."""
    result = getattr(service, method)(*args, **kwargs)
    return await result if inspect.isawaitable(result) else result


def tool_data(result):
    """Read FastMCP's structured result, with its standard JSON text fallback."""
    if isinstance(getattr(result, "data", None), (dict, list, str, int, float, bool)):
        return result.data
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return structured
    texts = [item.text for item in getattr(result, "content", []) if hasattr(item, "text")]
    assert len(texts) == 1, f"Expected one JSON tool result: {result!r}"
    try:
        return json.loads(texts[0])
    except json.JSONDecodeError:
        return texts[0]


@asynccontextmanager
async def gateway_server(state_dir):
    """Run the contract app under Uvicorn on a real loopback HTTP socket."""
    import uvicorn
    from fastapi import FastAPI

    app = importlib.import_module("p0.gateway.app").create_app(state_dir)
    assert isinstance(app, FastAPI)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(128)
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="on"))
    errors = []

    def serve():
        try:
            server.run(sockets=[sock])
        except BaseException as error:
            errors.append(error)

    thread = threading.Thread(target=serve, name="p0-independent-uvicorn", daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    try:
        while not server.started:
            if errors or not thread.is_alive():
                raise AssertionError(f"Gateway failed to start: {errors!r}")
            if time.monotonic() > deadline:
                raise AssertionError("Gateway lifespan did not finish startup within 15 seconds")
            await asyncio.sleep(0.02)
        yield f"http://127.0.0.1:{port}", app
    finally:
        server.should_exit = True
        await asyncio.to_thread(thread.join, 15)
        sock.close()
        assert not thread.is_alive(), "Gateway lifespan failed to release its server on shutdown"
        assert not errors, f"Gateway server failed: {errors!r}"


@pytest.fixture
async def gateway(tmp_path):
    async with gateway_server(tmp_path / "gateway") as server:
        yield server


@pytest.fixture
async def admin(gateway):
    async with httpx.AsyncClient(base_url=gateway[0], timeout=10, trust_env=False) as client:
        yield client


@pytest.fixture
async def memory(tmp_path):
    service = importlib.import_module("p0.memory.probe").build_memory(tmp_path / "memory")
    if inspect.isawaitable(service):
        service = await service
    try:
        yield service
    finally:
        await invoke(service, "close")

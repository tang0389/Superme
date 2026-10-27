"""Management routes over the synchronous HubRuntime service boundary."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from subergar.core.errors import HubError

from .models import (MCPCreate, MCPEnabled, MCPImport, MCPPatch, MCPTools, MCPVersion,
                     QueryVersion, ResourceCreate, ResourcePatch)


router = APIRouter()


def ready_runtime(request: Request):
    runtime = request.app.state.runtime
    if not runtime.started:
        raise HubError("not_ready", "Service is not ready.", status_code=503)
    return runtime


@router.get("/health")
async def health(request: Request):
    return {"status": "ok", "instance_id": request.app.state.runtime.instance_id}


@router.get("/ready")
async def ready(request: Request):
    runtime = request.app.state.runtime
    if not runtime.started:
        return JSONResponse(
            {"status": "not_ready", "instance_id": runtime.instance_id}, status_code=503
        )
    return {
        "status": "ready",
        "instance_id": runtime.instance_id,
        "schema_version": runtime.schema_version,
    }


@router.get("/api/v1/settings")
async def settings(request: Request):
    current = request.app.state.runtime.settings
    port_override = getattr(request.app.state, "listen_port_override", None)
    return {
        "schema_version": current.schema_version,
        "host": current.host,
        "port": current.port if port_override is None else port_override,
        "log_level": current.log_level,
    }


@router.get("/api/v1/resources")
async def list_resources(request: Request):
    runtime = ready_runtime(request)
    return {"items": await run_in_threadpool(runtime.registry.list)}


@router.post("/api/v1/resources", status_code=201)
async def create_resource(request: Request, payload: ResourceCreate):
    runtime = ready_runtime(request)
    return await run_in_threadpool(runtime.registry.create, payload.model_dump())


@router.get("/api/v1/resources/{id}")
async def get_resource(request: Request, id: str):
    runtime = ready_runtime(request)
    return await run_in_threadpool(runtime.registry.get, id)


@router.patch("/api/v1/resources/{id}")
async def update_resource(request: Request, id: str, payload: ResourcePatch):
    runtime = ready_runtime(request)
    return await run_in_threadpool(
        runtime.registry.update, id, payload.expected_version, payload.changes
    )


@router.delete("/api/v1/resources/{id}", status_code=204)
async def delete_resource(
    request: Request,
    id: str,
    expected_version: Annotated[QueryVersion, Query()],
):
    runtime = ready_runtime(request)
    await run_in_threadpool(runtime.registry.delete, id, expected_version)
    return Response(status_code=204)


def ready_manager(request: Request):
    ready_runtime(request)
    return request.app.state.mcp_manager


@router.get("/api/v1/mcp/servers")
async def list_mcp_servers(request: Request):
    manager = ready_manager(request)
    return {"items": await run_in_threadpool(manager.list)}


@router.post("/api/v1/mcp/servers", status_code=201)
async def create_mcp_server(request: Request, payload: MCPCreate):
    return await run_in_threadpool(ready_manager(request).create, payload.model_dump())


@router.post("/api/v1/mcp/import", status_code=201)
async def import_mcp_servers(request: Request, payload: MCPImport):
    items = await run_in_threadpool(ready_manager(request).import_servers, payload.document)
    return {"items": items}


@router.get("/api/v1/mcp/servers/{id}")
async def get_mcp_server(request: Request, id: str):
    return await run_in_threadpool(ready_manager(request).get, id)


@router.patch("/api/v1/mcp/servers/{id}")
async def patch_mcp_server(request: Request, id: str, payload: MCPPatch):
    changes = payload.model_dump(exclude_unset=True, exclude={"expected_version"})
    return await run_in_threadpool(ready_manager(request).patch, id, payload.expected_version, changes)


@router.post("/api/v1/mcp/servers/{id}/test")
async def test_mcp_server(request: Request, id: str, payload: MCPVersion):
    return await ready_manager(request).test(id, payload.expected_version)


@router.put("/api/v1/mcp/servers/{id}/tools")
async def select_mcp_tools(request: Request, id: str, payload: MCPTools):
    return await run_in_threadpool(ready_manager(request).select_tools, id, payload.expected_version, payload.selected_tools)


@router.put("/api/v1/mcp/servers/{id}/enabled")
async def enable_mcp_server(request: Request, id: str, payload: MCPEnabled):
    return await run_in_threadpool(ready_manager(request).set_enabled, id, payload.expected_version, payload.enabled)


@router.delete("/api/v1/mcp/servers/{id}", status_code=204)
async def delete_mcp_server(request: Request, id: str, expected_version: Annotated[QueryVersion, Query()]):
    await run_in_threadpool(ready_manager(request).delete, id, expected_version)
    return Response(status_code=204)

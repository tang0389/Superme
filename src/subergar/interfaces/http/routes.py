"""Management routes over the synchronous HubRuntime service boundary."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from subergar.core.errors import HubError

from .models import QueryVersion, ResourceCreate, ResourcePatch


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

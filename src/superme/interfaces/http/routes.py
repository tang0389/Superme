"""Management routes over the synchronous HubRuntime service boundary."""

from __future__ import annotations

import os
import time
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from pathlib import Path
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from starlette.concurrency import run_in_threadpool

from superme.core import backup as backup_module, icons as icons_module, library as library_module, onboarding, tools as tools_module
from superme.core.client_tokens import KINDS
from superme.core.errors import HubError

from .models import (APICreate, APIPatch, APITest, CredentialCreate, CredentialPatch, MCPCreate, MCPEnabled,
                     ClientEnabled, LibraryFolderCreate, LibraryFolderPatch, LibraryHidden, MCPImport, MCPPatch, MCPServerPatch, MCPTools, MCPVersion, MemoryCreate, MemoryPatch, ExplainRequest, RankingConfig, SemanticConfig, TopicCreate, TopicPatch,
                     QueryVersion, ResourceCreate, DisplayOrder, ResourcePatch, SkillCreate, ToolCreate, ToolFile)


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


@router.get("/api/v1/resource-order")
async def display_order(request: Request):
    return {"lists": await run_in_threadpool(ready_runtime(request).registry.display_order)}


@router.put("/api/v1/resource-order", status_code=204)
async def set_display_order(request: Request, payload: DisplayOrder):
    await run_in_threadpool(ready_runtime(request).registry.set_display_order, payload.name, payload.keys)
    return Response(status_code=204)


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
    return {"items": await run_in_threadpool(lambda: [manager.with_oauth(item) for item in manager.list()])}


@router.post("/api/v1/mcp/servers", status_code=201)
async def create_mcp_server(request: Request, payload: MCPCreate):
    manager = ready_manager(request)
    return await run_in_threadpool(lambda: manager.with_oauth(manager.create(payload.model_dump())))


@router.post("/api/v1/mcp/import", status_code=201)
async def import_mcp_servers(request: Request, payload: MCPImport):
    return await run_in_threadpool(ready_manager(request).import_servers, payload.document)


@router.get("/api/v1/mcp/servers/{id}")
async def get_mcp_server(request: Request, id: str):
    manager = ready_manager(request)
    return await run_in_threadpool(lambda: manager.with_oauth(manager.get(id)))


@router.patch("/api/v1/mcp/servers/{id}")
async def patch_mcp_server(request: Request, id: str, payload: MCPServerPatch):
    changes = payload.model_dump(exclude_unset=True, exclude={"expected_version", "keep_secrets"})
    manager = ready_manager(request)
    return await run_in_threadpool(lambda: manager.with_oauth(manager.patch(id, payload.expected_version, changes, payload.keep_secrets)))


@router.post("/api/v1/mcp/servers/{id}/test")
async def test_mcp_server(request: Request, id: str, payload: MCPVersion):
    manager = ready_manager(request)
    return await run_in_threadpool(manager.with_oauth, await manager.test(id, payload.expected_version))


@router.put("/api/v1/mcp/servers/{id}/tools")
async def select_mcp_tools(request: Request, id: str, payload: MCPTools):
    manager = ready_manager(request)
    return await run_in_threadpool(lambda: manager.with_oauth(manager.select_tools(id, payload.expected_version, payload.selected_tools)))


@router.put("/api/v1/mcp/servers/{id}/enabled")
async def enable_mcp_server(request: Request, id: str, payload: MCPEnabled):
    manager = ready_manager(request)
    return await run_in_threadpool(lambda: manager.with_oauth(manager.set_enabled(id, payload.expected_version, payload.enabled)))


@router.post("/api/v1/mcp/servers/{id}/oauth/start")
async def start_mcp_oauth(request: Request, id: str, payload: MCPVersion):
    """The authorization URL to open in the system browser; the browser comes back to /oauth/callback."""
    return await ready_manager(request).oauth_start(id, payload.expected_version, _mcp_url(request).removesuffix("/mcp") + "/oauth/callback")


@router.delete("/api/v1/mcp/servers/{id}/oauth/pending", status_code=204)
async def cancel_mcp_oauth(request: Request, id: str):
    ready_manager(request).oauth_cancel(id)
    return Response(status_code=204)


@router.delete("/api/v1/mcp/servers/{id}/oauth", status_code=204)
async def sign_out_mcp_oauth(request: Request, id: str, expected_version: Annotated[QueryVersion, Query()]):
    await ready_manager(request).oauth_sign_out(id, expected_version)
    return Response(status_code=204)


@router.get("/oauth/callback")
async def mcp_oauth_callback(request: Request):
    """No access token here (a browser navigation); only a state Superme issued counts. Plain text, nothing echoed
    before the state matched."""
    status, text = await ready_manager(request).oauth_callback(dict(request.query_params))
    return PlainTextResponse(text, status_code=status, headers={"Cache-Control": "no-store"})


@router.delete("/api/v1/mcp/servers/{id}", status_code=204)
async def delete_mcp_server(request: Request, id: str, expected_version: Annotated[QueryVersion, Query()]):
    await run_in_threadpool(ready_manager(request).delete, id, expected_version)
    return Response(status_code=204)


def ready_tools(request: Request):
    ready_runtime(request)
    return request.app.state.tools


@router.get("/api/v1/tools")
async def list_tools(request: Request):
    return {"items": await run_in_threadpool(ready_tools(request).list)}


@router.post("/api/v1/tools", status_code=201)
async def create_tool(request: Request, payload: ToolCreate):
    return await run_in_threadpool(ready_tools(request).create, payload.model_dump())


@router.post("/api/v1/tools/functions")
async def list_tool_functions(request: Request, payload: ToolFile):
    ready_tools(request)
    return {"functions": await run_in_threadpool(tools_module.list_functions, payload.file)}


@router.get("/api/v1/tools/{id}")
async def get_tool(request: Request, id: str):
    return await run_in_threadpool(ready_tools(request).get, id)


@router.patch("/api/v1/tools/{id}")
async def patch_tool(request: Request, id: str, payload: MCPPatch):
    changes = payload.model_dump(exclude_unset=True, exclude={"expected_version"})
    return await run_in_threadpool(ready_tools(request).patch, id, payload.expected_version, changes)


@router.post("/api/v1/tools/{id}/test")
async def test_tool(request: Request, id: str, payload: MCPVersion):
    return await ready_tools(request).test(id, payload.expected_version)


@router.put("/api/v1/tools/{id}/enabled")
async def enable_tool(request: Request, id: str, payload: MCPEnabled):
    return await run_in_threadpool(ready_tools(request).set_enabled, id, payload.expected_version, payload.enabled)


@router.delete("/api/v1/tools/{id}", status_code=204)
async def delete_tool(request: Request, id: str, expected_version: Annotated[QueryVersion, Query()]):
    await run_in_threadpool(ready_tools(request).delete, id, expected_version)
    return Response(status_code=204)


def ready_credentials(request: Request):
    ready_runtime(request)
    return request.app.state.credentials


def ready_gateway(request: Request):
    ready_runtime(request)
    return request.app.state.api_gateway


@router.get("/api/v1/credentials")
async def list_credentials(request: Request):
    return {"items": await run_in_threadpool(ready_credentials(request).list)}


@router.post("/api/v1/credentials", status_code=201)
async def create_credential(request: Request, payload: CredentialCreate):
    return await run_in_threadpool(ready_credentials(request).create, payload.name, payload.secret)


@router.put("/api/v1/credentials/{id}")
async def update_credential(request: Request, id: str, payload: CredentialPatch):
    changes = payload.model_dump(exclude_unset=True)
    return await run_in_threadpool(ready_credentials(request).update, id, **changes)


@router.delete("/api/v1/credentials/{id}", status_code=204)
async def delete_credential(request: Request, id: str):
    await run_in_threadpool(ready_credentials(request).delete, id)
    return Response(status_code=204)


@router.get("/api/v1/api/connections")
async def list_api_connections(request: Request):
    return {"items": await run_in_threadpool(ready_gateway(request).list)}


@router.post("/api/v1/api/connections", status_code=201)
async def create_api_connection(request: Request, payload: APICreate):
    return await run_in_threadpool(ready_gateway(request).create, payload.model_dump())


@router.get("/api/v1/api/connections/{id}")
async def get_api_connection(request: Request, id: str):
    return await run_in_threadpool(ready_gateway(request).get, id)


@router.patch("/api/v1/api/connections/{id}")
async def patch_api_connection(request: Request, id: str, payload: APIPatch):
    changes = payload.model_dump(exclude_unset=True, exclude={"expected_version", "keep_secrets"})
    return await run_in_threadpool(ready_gateway(request).patch, id, payload.expected_version, changes, payload.keep_secrets)


@router.post("/api/v1/api/connections/{id}/test")
async def test_api_connection(request: Request, id: str, payload: APITest):
    return await ready_gateway(request).test(id, payload.expected_version, payload.endpoint)


@router.put("/api/v1/api/connections/{id}/enabled")
async def enable_api_connection(request: Request, id: str, payload: MCPEnabled):
    return await run_in_threadpool(ready_gateway(request).set_enabled, id, payload.expected_version, payload.enabled)


@router.delete("/api/v1/api/connections/{id}", status_code=204)
async def delete_api_connection(request: Request, id: str, expected_version: Annotated[QueryVersion, Query()]):
    await run_in_threadpool(ready_gateway(request).delete, id, expected_version)
    return Response(status_code=204)


def ready_skills(request: Request):
    ready_runtime(request)
    return request.app.state.skills


@router.get("/api/v1/skills")
async def list_skills(request: Request):
    return {"items": await run_in_threadpool(ready_skills(request).list)}


@router.post("/api/v1/skills", status_code=201)
async def import_skill(request: Request, payload: SkillCreate):
    return await run_in_threadpool(ready_skills(request).create, payload.path)


@router.get("/api/v1/skills/{id}")
async def get_skill(request: Request, id: str):
    return await run_in_threadpool(ready_skills(request).get, id)


@router.get("/api/v1/skills/{id}/content")
async def skill_content(request: Request, id: str):
    return await run_in_threadpool(ready_skills(request).content, id)


@router.post("/api/v1/skills/{id}/reimport")
async def reimport_skill(request: Request, id: str, payload: MCPVersion):
    return await run_in_threadpool(ready_skills(request).reimport, id, payload.expected_version)


@router.put("/api/v1/skills/{id}/enabled")
async def enable_skill(request: Request, id: str, payload: MCPEnabled):
    return await run_in_threadpool(ready_skills(request).set_enabled, id, payload.expected_version, payload.enabled)


@router.delete("/api/v1/skills/{id}", status_code=204)
async def delete_skill(request: Request, id: str, expected_version: Annotated[QueryVersion, Query()]):
    await run_in_threadpool(ready_skills(request).delete, id, expected_version)
    return Response(status_code=204)


def ready_memory(request: Request):
    ready_runtime(request)
    return request.app.state.memory


@router.get("/api/v1/memory/entries")
async def list_memory(request: Request, q: Annotated[str | None, Query(max_length=200)] = None,
                      scope: Annotated[str | None, Query(max_length=200)] = None,
                      tag: Annotated[str | None, Query(max_length=32)] = None,
                      suppressed: bool = False, unfiled: bool = False,
                      limit: Annotated[int, Query(ge=1, le=200)] = 50):
    items = await run_in_threadpool(ready_memory(request).list, query=q, scope=scope, tag=tag, suppressed=suppressed,
                                    unfiled=unfiled, limit=limit)
    return {"items": items}


@router.post("/api/v1/memory/entries", status_code=201)
async def create_memory(request: Request, payload: MemoryCreate):
    entry = await run_in_threadpool(ready_memory(request).create, payload.model_dump(), "user")
    request.app.state.retrieval.changed()
    return entry


@router.get("/api/v1/memory/entries/{id}")
async def get_memory(request: Request, id: str):
    return await run_in_threadpool(ready_memory(request).get, id)


@router.get("/api/v1/memory/entries/{id}/history")
async def memory_history(request: Request, id: str):
    return {"items": await run_in_threadpool(ready_memory(request).history, id)}


@router.patch("/api/v1/memory/entries/{id}")
async def patch_memory(request: Request, id: str, payload: MemoryPatch):
    changes = payload.model_dump(exclude_unset=True, exclude={"expected_version"})
    entry = await run_in_threadpool(ready_memory(request).update, id, payload.expected_version, changes)
    request.app.state.retrieval.changed()
    return entry


@router.delete("/api/v1/memory/entries/{id}", status_code=204)
async def delete_memory(request: Request, id: str, expected_version: Annotated[QueryVersion, Query()]):
    await run_in_threadpool(ready_memory(request).delete, id, expected_version)
    await run_in_threadpool(request.app.state.retrieval.forget, id)
    return Response(status_code=204)


def ready_topics(request: Request):
    ready_runtime(request)
    return request.app.state.retrieval.topics


@router.get("/api/v1/memory/topics")
async def list_topics(request: Request):
    return await run_in_threadpool(ready_topics(request).list)


@router.post("/api/v1/memory/topics", status_code=201)
async def create_topic(request: Request, payload: TopicCreate):
    return await run_in_threadpool(ready_topics(request).create, payload.model_dump())


@router.get("/api/v1/memory/topics/{id}")
async def get_topic(request: Request, id: str):
    return await run_in_threadpool(ready_topics(request).get, id)


@router.patch("/api/v1/memory/topics/{id}")
async def patch_topic(request: Request, id: str, payload: TopicPatch):
    changes = payload.model_dump(exclude_unset=True, exclude={"expected_version"})
    return await run_in_threadpool(ready_topics(request).update, id, payload.expected_version, changes)


@router.delete("/api/v1/memory/topics/{id}", status_code=204)
async def delete_topic(request: Request, id: str, expected_version: Annotated[QueryVersion, Query()]):
    await run_in_threadpool(ready_topics(request).delete, id, expected_version)
    return Response(status_code=204)


def ready_retrieval(request: Request):
    ready_runtime(request)
    return request.app.state.retrieval


@router.get("/api/v1/memory/retrieval")
async def get_retrieval(request: Request):
    return await run_in_threadpool(ready_retrieval(request).describe)


@router.put("/api/v1/memory/retrieval/semantic")
async def put_semantic(request: Request, payload: SemanticConfig):
    return await ready_retrieval(request).set_semantic(payload.model_dump())


@router.put("/api/v1/memory/retrieval/ranking")
async def put_ranking(request: Request, payload: RankingConfig):
    return await run_in_threadpool(ready_retrieval(request).set_ranking, payload.model_dump())


@router.put("/api/v1/memory/retrieval/{layer}")
async def put_unknown_layer(request: Request, layer: str):
    """The knowledge-graph layer is gone; any other layer name is not found (not 405)."""
    raise HubError("not_found", "Resource not found.", 404)


@router.post("/api/v1/memory/retrieval/explain")
async def explain_recall(request: Request, payload: ExplainRequest):
    """Debugging only: scripts/memory-explain.sh prints this; the UI and agents never call it."""
    return await ready_retrieval(request).explain(payload.model_dump())


@router.delete("/api/v1/memory/retrieval/{layer}")
async def disable_layer(request: Request, layer: str, expected_version: Annotated[QueryVersion, Query()]):
    return await run_in_threadpool(ready_retrieval(request).disable, layer, expected_version)


@router.post("/api/v1/memory/retrieval/{layer}/reindex")
async def reindex_layer(request: Request, layer: str, payload: MCPVersion):
    retrieval = ready_retrieval(request)
    result = await run_in_threadpool(retrieval.reindex, layer, payload.expected_version)
    retrieval.changed()
    return result


def ready_library(request: Request):
    ready_runtime(request)
    return request.app.state.library


@router.get("/api/v1/library/folders")
async def list_library_folders(request: Request):
    return {"items": await run_in_threadpool(ready_library(request).list)}


@router.post("/api/v1/library/folders", status_code=201)
async def create_library_folder(request: Request, payload: LibraryFolderCreate):
    return await run_in_threadpool(ready_library(request).create, payload.model_dump())


@router.patch("/api/v1/library/folders/{id}")
async def patch_library_folder(request: Request, id: str, payload: LibraryFolderPatch):
    changes = payload.model_dump(exclude_unset=True, exclude={"expected_version"})
    return await run_in_threadpool(ready_library(request).update, id, payload.expected_version, changes)


@router.put("/api/v1/library/folders/{id}/hidden")
async def put_library_hidden(request: Request, id: str, payload: LibraryHidden):
    return await run_in_threadpool(ready_library(request).set_hidden, id, payload.expected_version, payload.path, payload.hidden)


@router.delete("/api/v1/library/folders/{id}", status_code=204)
async def delete_library_folder(request: Request, id: str, expected_version: Annotated[QueryVersion, Query()]):
    await run_in_threadpool(ready_library(request).delete, id, expected_version)
    return Response(status_code=204)


LibraryPath = Annotated[str, Query(max_length=4096)]


@router.get("/api/v1/library/folders/{id}/entries")
async def library_entries(request: Request, id: str, path: LibraryPath = "", offset: Annotated[int, Query(ge=0)] = 0):
    library = ready_library(request)
    return await run_in_threadpool(lambda: library.browse(library.get(id), path, offset, agents=False))


@router.get("/api/v1/library/folders/{id}/read")
async def library_read(request: Request, id: str, path: LibraryPath, start_line: Annotated[int | None, Query(ge=1)] = None,
                       anchor: Annotated[str | None, Query(min_length=1, max_length=500)] = None,
                       pages: Annotated[str | None, Query(max_length=16)] = None):
    library = ready_library(request)
    result, _ = await run_in_threadpool(
        lambda: library.read(library.get(id), path, start_line=start_line, anchor=anchor, pages=pages, agents=False))
    return result


_MEDIA = {"pdf": "application/pdf", "text": "text/plain; charset=utf-8", "html": "text/plain; charset=utf-8"}


@router.get("/api/v1/library/folders/{id}/file")
async def library_file(request: Request, id: str, path: LibraryPath):
    library = ready_library(request)

    def locate():
        folder = library.get(id)
        target = library_module.resolve(folder, path, agents=False)
        if not Path(target).is_file():
            raise library_module.path_missing()
        kind = library_module.kind_of(target)
        media = library_module.IMAGES.get(Path(target).suffix.lower()) if kind == "image" else _MEDIA.get(kind)
        return target, media or "application/octet-stream"

    target, media = await run_in_threadpool(locate)
    return FileResponse(target, media_type=media, headers={
        "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox", "Cache-Control": "no-store"})


@router.get("/api/v1/library/search")
async def library_search(request: Request, q: Annotated[str, Query(min_length=1, max_length=200)],
                         folder: Annotated[str | None, Query(max_length=64)] = None, path: LibraryPath | None = None,
                         limit: Annotated[int, Query(ge=1, le=100)] = 20):
    library = ready_library(request)

    def run():
        if path is not None and folder is None:
            raise HubError("validation_error", "Invalid resource fields.", 422)
        folders = [library.by_name(folder)] if folder is not None else library.list()
        return library.search(folders, q, path, limit, agents=False)

    return await run_in_threadpool(run)


def ready_graph(request: Request):
    ready_runtime(request)
    return request.app.state.library.graph


# The user's view of the Library knowledge graph includes items hidden from Agents, marked hidden.
@router.get("/api/v1/library/graph")
async def graph_overview(request: Request, depth: int = 2):
    return await run_in_threadpool(ready_graph(request).query, {"depth": depth}, agents=False)


@router.get("/api/v1/library/graph/nodes")
async def graph_nodes(request: Request, kind: Annotated[str | None, Query(alias="type")] = None):
    return await run_in_threadpool(ready_graph(request).listing, kind)


@router.get("/api/v1/library/graph/map")
async def graph_map(request: Request, node: str, depth: int = 2):
    return await run_in_threadpool(ready_graph(request).map, node, depth)


@router.get("/api/v1/library/graph/search")
async def graph_search(request: Request, q: str = ""):
    return await run_in_threadpool(ready_graph(request).query, {"search": q}, agents=False)


@router.get("/api/v1/library/graph/nodes/{id}")
async def graph_node(request: Request, id: str, depth: int = 2):
    return await run_in_threadpool(ready_graph(request).query, {"node": id, "depth": depth}, agents=False)


@router.get("/api/v1/library/graph/records/{id}")
async def graph_record(request: Request, id: str):
    # A record shows inside node details (a result row's ranking, a record row's details), never as a page.
    return await run_in_threadpool(ready_graph(request).query, {"record": id}, agents=False)


@router.get("/api/v1/library/graph/papers")
async def graph_papers(request: Request, folder: str | None = None, path: str | None = None):
    return await run_in_threadpool(ready_graph(request).papers_at, folder, path)  # Show in graph for one file


@router.get("/api/v1/library/graph/log")
async def graph_log(request: Request, before: int | None = None, item: str | None = None):
    return await run_in_threadpool(ready_graph(request).log, item, before, agents=False)


@router.delete("/api/v1/library/graph/nodes/{id}", status_code=204)
async def graph_delete_node(request: Request, id: str):
    await run_in_threadpool(ready_graph(request).remove, "node", id)
    return Response(status_code=204)


@router.delete("/api/v1/library/graph/relations/{id}", status_code=204)
async def graph_delete_relation(request: Request, id: str):
    await run_in_threadpool(ready_graph(request).remove, "relation", id)
    return Response(status_code=204)


@router.delete("/api/v1/library/graph/attachments/{id}", status_code=204)
async def graph_delete_attachment(request: Request, id: str):
    # The user takes a paper off a node; a paper nothing uses any more goes with it, its file stays.
    await run_in_threadpool(ready_graph(request).remove, "attachment", id)
    return Response(status_code=204)


@router.delete("/api/v1/library/graph/results/{id}", status_code=204)
async def graph_delete_result(request: Request, id: str):
    # The user deletes one result; a record or paper nothing uses any more goes with it.
    await run_in_threadpool(ready_graph(request).remove, "result", id)
    return Response(status_code=204)


# The user's view of the Library wiki (full addresses, file links marked); Agents use library_wiki_read / _write.
def ready_wiki(request: Request):
    ready_runtime(request)
    return request.app.state.library.wiki


@router.get("/api/v1/library/wiki/pages")
async def wiki_pages(request: Request):
    return await run_in_threadpool(ready_wiki(request).listing)


@router.get("/api/v1/library/wiki/search")
async def wiki_search(request: Request, q: str = ""):
    return await run_in_threadpool(ready_wiki(request).read, {"search": q}, agents=False)


@router.get("/api/v1/library/wiki/pages/{name}")
async def wiki_page(request: Request, name: str):
    return await run_in_threadpool(ready_wiki(request).page, name)


@router.delete("/api/v1/library/wiki/pages/{name}", status_code=204)
async def wiki_delete(request: Request, name: str):
    await run_in_threadpool(ready_wiki(request).remove, name)
    return Response(status_code=204)


@router.get("/api/v1/library/wiki/pages/{name}/history")
async def wiki_history(request: Request, name: str, before: int | None = None):
    return await run_in_threadpool(ready_wiki(request).history, name, before)


@router.get("/api/v1/library/wiki/pages/{name}/versions/{version}")
async def wiki_version(request: Request, name: str, version: int):
    return await run_in_threadpool(ready_wiki(request).version, name, version)


@router.post("/api/v1/library/wiki/pages/{name}/versions/{version}/restore")
async def wiki_restore(request: Request, name: str, version: int):
    return await run_in_threadpool(ready_wiki(request).restore, name, version)


@router.get("/api/v1/backup/modules")
async def backup_modules(request: Request):
    runtime = ready_runtime(request)
    return {"modules": await run_in_threadpool(backup_module.current, runtime.paths)}


@router.get("/api/v1/backup")
async def create_backup(request: Request, modules: str | None = None):
    """?modules=memory,graph,... chooses the modules; none given means all."""
    runtime = ready_runtime(request)
    chosen = backup_module.modules(modules.split(",") if modules is not None else None)
    started = time.perf_counter()
    try:
        data = await run_in_threadpool(backup_module.create, runtime.paths, chosen)
    except HubError:
        raise
    except Exception:
        raise HubError("backup_failed", "Backup could not be created.", 500) from None
    await run_in_threadpool(runtime.log, "backup_created", bytes=len(data), modules=",".join(chosen),
                            duration_ms=round((time.perf_counter() - started) * 1000, 3))
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="superme-backup-{backup_module.stamp()}.zip"', "Cache-Control": "no-store"})


@router.get("/api/v1/backup/restore")
async def restore_choices(request: Request):
    runtime = ready_runtime(request)
    return {"copies": await run_in_threadpool(backup_module.copies, runtime.paths)}


@router.get("/api/v1/backup/restore/result")
async def restore_result(request: Request):
    """{"result": "restored" | "failed" | null}: how the restore applied at the last restart ended."""
    runtime = ready_runtime(request)
    return {"result": await run_in_threadpool(backup_module.last_result, runtime.paths)}


async def _receive(request: Request, path, descriptor) -> None:
    """An uploaded backup, written to disk as it arrives, never held whole in memory."""
    with os.fdopen(descriptor, "wb") as handle:
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > backup_module.UPLOAD_LIMIT:
                raise HubError("too_large", "The file is larger than 256 MB.", 413)
            handle.write(chunk)


async def _json_body(request: Request) -> dict | None:
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        return None
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HubError("validation_error", "Invalid resource fields.", 422)
    return body


@router.post("/api/v1/backup/restore/check")
async def check_backup(request: Request):
    """The modules a daily backup or an uploaded file holds, with counts; an upload is kept under a token until restored."""
    runtime = ready_runtime(request)
    body = await _json_body(request)
    if body is not None:
        if set(body) != {"copy"} or not isinstance(body["copy"], str):
            raise HubError("validation_error", "Invalid resource fields.", 422)
        path, _ = backup_module.located(runtime.paths, body["copy"])
        return {"file": body["copy"], "modules": await run_in_threadpool(backup_module.contents, path)}
    token, path, descriptor = await run_in_threadpool(backup_module.upload_target, runtime.paths)
    try:
        await _receive(request, path, descriptor)
        listed = await run_in_threadpool(backup_module.contents, path)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return {"file": token, "modules": listed}


@router.post("/api/v1/backup/restore", status_code=202)
async def restore_backup(request: Request):
    """Check and keep the chosen backup, then restart; `python -m superme` applies it before the backend starts.
    {"file", "modules"} adds the chosen resources now (gaps only) and restores the chosen data modules at the restart."""
    runtime = ready_runtime(request)
    body = await _json_body(request)
    resources = None
    if body is not None and "file" in body:
        if set(body) != {"file", "modules"}:
            raise HubError("validation_error", "Invalid resource fields.", 422)
        chosen = backup_module.modules(body["modules"])
        path, uploaded = backup_module.located(runtime.paths, body["file"])
        data = [module for module in chosen if module in backup_module.DATA]
        resources = []
        if any(module in backup_module.RESOURCES for module in chosen):
            state = request.app.state
            resources = await run_in_threadpool(backup_module.restore_resources, state, runtime.paths, path, chosen)
            await run_in_threadpool(runtime.log, "backup_resources_restored", modules=",".join(m for m in chosen if m not in data),
                                    added=sum(item["result"] == "added" for item in resources), skipped=sum(item["result"] != "added" for item in resources))
        if not data:
            if uploaded:
                path.unlink(missing_ok=True)
            return {"resources": resources, "restarting": False}
        await run_in_threadpool(lambda: backup_module.stage(runtime.paths, **({"upload": path} if uploaded else {"copy": body["file"]}), chosen=data))
    elif body is not None:
        if set(body) != {"copy"} or not isinstance(body["copy"], str):
            raise HubError("validation_error", "Invalid resource fields.", 422)
        await run_in_threadpool(lambda: backup_module.stage(runtime.paths, copy=body["copy"]))
    else:
        upload, descriptor = await run_in_threadpool(backup_module.upload_path, runtime.paths)
        try:
            await _receive(request, upload, descriptor)
            await run_in_threadpool(lambda: backup_module.stage(runtime.paths, upload=upload))
        finally:
            upload.unlink(missing_ok=True)
    extra = {} if resources is None else {"resources": resources}
    stop = getattr(request.app.state, "stop_server", None)
    if stop is None:
        return {**extra, "restarting": False}
    request.app.state.restart = True
    stop()
    return {**extra, "restarting": True}


@router.get("/api/v1/storage")
async def storage(request: Request):
    runtime = ready_runtime(request)
    return {"items": await run_in_threadpool(backup_module.storage, runtime.paths)}


@router.post("/api/v1/storage/clear")
async def clear_storage(request: Request):
    runtime = ready_runtime(request)
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or set(body) != {"keys"} or not isinstance(body["keys"], list) \
            or not all(isinstance(key, str) for key in body["keys"]):
        raise HubError("validation_error", "Invalid resource fields.", 422)
    return {"items": await run_in_threadpool(backup_module.clear, runtime.paths, body["keys"])}


@router.get("/api/v1/icons")
async def resource_icon(request: Request, src: Annotated[str, Query(min_length=9, max_length=2048)]):
    """A resource's official icon from the image cache, downloaded on first view."""
    runtime = ready_runtime(request)

    def known() -> bool:  # only icons of the user's own resources
        shown = {item.get("icon") for item in ready_manager(request).list()} | {item.get("icon") for item in ready_skills(request).list()}
        return src in shown | {icons_module.site_icon(item.get("base_url") or "") for item in ready_gateway(request).list()}

    found = await run_in_threadpool(icons_module.cached, runtime.paths.data, src) \
        if src.startswith("https://") and await run_in_threadpool(known) else None
    if found is None:
        raise HubError("not_found", "Resource not found.", 404)
    return Response(found[0], media_type=found[1], headers={
        "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox", "Cache-Control": "no-store"})


def ready_clients(request: Request):
    ready_runtime(request)
    return request.app.state.clients


@router.get("/api/v1/clients")
async def list_clients(request: Request):
    return {"items": await run_in_threadpool(ready_clients(request).list)}


@router.get("/api/v1/clients/{id}/activity")
async def client_activity(request: Request, id: str):
    """The client's newest calls through /mcp, newest first (tool names and outcomes only)."""
    return {"items": await run_in_threadpool(ready_clients(request).activity, id)}


@router.put("/api/v1/clients/{id}/enabled")
async def enable_client(request: Request, id: str, payload: ClientEnabled):
    return await run_in_threadpool(ready_clients(request).set_enabled, id, payload.enabled)


@router.delete("/api/v1/clients/{id}", status_code=204)
async def forget_client(request: Request, id: str):
    await run_in_threadpool(ready_clients(request).forget, id)
    return Response(status_code=204)


def _mcp_url(request: Request) -> str:
    runtime = request.app.state.runtime
    port = getattr(request.app.state, "listen_port_override", None)
    return onboarding.mcp_url(runtime.settings.host, runtime.settings.port if port is None else port)


def _enabled_skills(request: Request) -> list[tuple[str, Path]]:
    return request.app.state.skills.enabled_copies()


def _clients_folder(request: Request) -> Path:
    return request.app.state.skills.clients_folder()


def _attachment(data: bytes, filename: str) -> Response:
    return Response(content=data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/api/v1/onboarding")
async def onboarding_info(request: Request):
    ready_runtime(request)
    return await run_in_threadpool(lambda: onboarding.info(_mcp_url(request), _enabled_skills(request), _clients_folder(request)))


@router.post("/api/v1/onboarding/exports/{kind}")
async def onboarding_export(request: Request, kind: str):
    """One installation of one client: every export carries a new token of its own, shown only here."""
    runtime = ready_runtime(request)
    if kind not in KINDS:
        raise HubError("not_found", "Export was not found.", 404)

    def build():
        token, url, folder = runtime.client_tokens.create(kind), _mcp_url(request), _clients_folder(request)
        if kind == "claude-desktop":
            return _attachment(onboarding.mcpb_bundle(url, token), "superme.mcpb")
        if kind == "chatgpt":
            return _attachment(onboarding.chatgpt_bundle(url, folder, token), "superme-chatgpt-plugin.zip")
        return {"text": onboarding.snippets(url, token, folder)[onboarding.EXPORT_SNIPPETS[kind]]}
    return await run_in_threadpool(build)


@router.get("/api/v1/onboarding/skills.zip")
async def onboarding_skills(request: Request):
    ready_runtime(request)
    return _attachment(await run_in_threadpool(lambda: onboarding.skills_bundle(_enabled_skills(request))), "superme-skills.zip")


@router.post("/api/v1/shutdown", status_code=202)
async def shutdown(request: Request):
    # The callback is injected by `python -m superme`; an embedded app has nothing to stop.
    stop = getattr(request.app.state, "stop_server", None)
    if stop is None:
        raise HubError("shutdown_unavailable", "Shutdown is not available in this process.", status_code=503)
    await run_in_threadpool(request.app.state.runtime.log, "shutdown_requested")
    stop()
    return {"status": "stopping"}

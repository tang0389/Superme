"""Focused real FastMCP client checks over an in-process ASGI HTTP transport."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
import httpx2

from .app import create_app, workspace_directory


def check_path_rejections(state_dir: Path) -> None:
    """Keep rejected targets inside this project even if validation regresses."""
    # Each target is outside only the narrowed test root, never the real project.
    # Run synchronously after app shutdown; the environment change is process-local.
    with TemporaryDirectory(prefix="path-boundary-", dir=state_dir) as temporary:
        boundary_dir = Path(temporary)
        narrowed_root = boundary_dir / "allowed"
        sibling = boundary_dir / "sibling"
        narrowed_root.mkdir()
        sibling.mkdir()
        link = narrowed_root / "escape-link"
        original_root = os.environ["SUBERGAR_WORKSPACE_ROOT"]
        try:
            os.environ["SUBERGAR_WORKSPACE_ROOT"] = str(narrowed_root)
            for outside in [
                sibling / "rejected-direct",
                narrowed_root / ".." / "sibling" / "rejected-traversal",
            ]:
                try:
                    create_app(outside)
                except ValueError:
                    pass
                else:
                    raise AssertionError("Outside test state_dir was accepted")
            link.symlink_to(sibling, target_is_directory=True)
            try:
                create_app(link / "rejected-symlink")
            except ValueError:
                pass
            else:
                raise AssertionError("Test symlink escape was accepted")
        finally:
            os.environ["SUBERGAR_WORKSPACE_ROOT"] = original_root
            if link.is_symlink():
                link.unlink()


async def run_smoke() -> dict:
    state_dir = workspace_directory(
        Path(os.environ["SUBERGAR_P0_STATE_DIR"]) / "smoke"
    )
    app = create_app(state_dir / "app")

    def http_client_factory(**kwargs):
        return httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), **kwargs
        )

    def client(name):
        return Client(
            StreamableHttpTransport(
                "http://localhost/mcp", httpx_client_factory=http_client_factory
            ),
            name=name,
            cache=False,
        )

    async with app.router.lifespan_context(app):
        assert app.state.gateway.running
        assert app.state.upstream_fixture.running
        async with (
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app),
                base_url="http://localhost",
            ) as admin,
            client("probe-alpha") as alpha,
            client("probe-beta") as beta,
        ):
            health = (await admin.get("/health")).json()
            ids = await asyncio.gather(
                alpha.call_tool("p0_identity"), beta.call_tool("p0_identity")
            )
            assert health["status"] == "ok"
            assert all(r.data["instance_id"] == health["instance_id"] for r in ids)
            tools = {tool.name for tool in await alpha.list_tools(cache_mode="bypass")}
            assert {"p0_identity", "p0_echo", "p0_increment", "fixture_echo", "fixture_fail"} <= tools

            async def exercise(index):
                active_client = alpha if index % 2 == 0 else beta
                fields = {"message": f"消息-{index}", "caller_tag": f"caller-{index}"}
                echoed, incremented, upstream = await asyncio.gather(
                    active_client.call_tool("p0_echo", fields),
                    active_client.call_tool("p0_increment"),
                    active_client.call_tool("fixture_echo", fields),
                )
                assert echoed.data == fields
                assert upstream.data == fields | {
                    "upstream_instance_id": app.state.upstream_fixture.instance_id
                }
                return incremented.data["value"]

            totals = await asyncio.gather(*(exercise(i) for i in range(40)))
            assert sorted(totals) == list(range(1, 41))
            assert (await beta.call_tool("p0_increment", {"amount": 2})).data == {"value": 42}

            disabled = await admin.put("/api/v1/tools/p0_echo", json={"enabled": False})
            assert disabled.status_code == 200
            for active_client in [alpha, beta]:
                assert "p0_echo" not in {
                    t.name for t in await active_client.list_tools(cache_mode="bypass")
                }
                cached_call = await active_client.call_tool(
                    "p0_echo", {"message": "old-cache", "caller_tag": "stale"},
                    raise_on_error=False,
                )
                assert cached_call.is_error
            enabled = await admin.put("/api/v1/tools/p0_echo", json={"enabled": True})
            assert enabled.status_code == 200
            assert "p0_echo" in {t.name for t in await alpha.list_tools(cache_mode="bypass")}
            assert (await beta.call_tool("p0_echo", {"message": "again", "caller_tag": "beta"})).data == {
                "message": "again", "caller_tag": "beta"
            }

            invalid_http = [{}, {"enabled": "false"}, {"enabled": 0},
                            {"enabled": None}, {"enabled": False, "extra": True}]
            for body in invalid_http:
                assert 400 <= (await admin.put("/api/v1/tools/p0_echo", json=body)).status_code < 500
            invalid_amounts = [0, -1, True, "2", 1.5, None]
            for amount in invalid_amounts:
                result = await beta.call_tool(
                    "p0_increment", {"amount": amount}, raise_on_error=False
                )
                assert result.is_error
            for fields in [{"message": 2, "caller_tag": "beta"}, {"message": "missing-tag"}]:
                assert (await alpha.call_tool("p0_echo", fields, raise_on_error=False)).is_error

            assert (await alpha.call_tool("fixture_fail", raise_on_error=False)).is_error
            assert (await beta.call_tool("p0_increment")).data == {"value": 43}
            assert app.state.gateway.value == 43

    assert not app.state.gateway.running
    assert not app.state.upstream_fixture.running
    assert (app.state.gateway.starts, app.state.gateway.stops) == (1, 1)
    assert (app.state.upstream_fixture.starts, app.state.upstream_fixture.stops) == (1, 1)

    check_path_rejections(state_dir)

    return {
        "evidence": "real FastMCP clients over ASGI-backed stateless Streamable HTTP; no sockets",
        "clients": 2,
        "concurrent_request_groups": 40,
        "counter": 43,
        "request_fields_isolated": True,
        "disabled_list_and_cached_call_rejected": True,
        "reenabled": True,
        "invalid_http_cases": len(invalid_http),
        "invalid_increment_cases": len(invalid_amounts),
        "invalid_echo_cases": 2,
        "upstream": "namespaced in-process FastMCP mount, echo and controlled error",
        "gateway_and_upstream_lifecycle": "one start and one stop each",
        "outside_and_symlink_paths_rejected": True,
    }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run_smoke()), ensure_ascii=False, indent=2))

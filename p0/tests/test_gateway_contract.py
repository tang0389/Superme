"""Frozen gateway behavior, exercised by genuine FastMCP HTTP clients."""
from __future__ import annotations

import asyncio

from fastmcp import Client
import pytest

from conftest import tool_data


@pytest.mark.asyncio
async def test_lifecycle_health_identity_and_two_clients(gateway, admin):
    health = await admin.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert isinstance(body["instance_id"], str) and body["instance_id"]
    assert "/Users/" not in body["instance_id"]
    async with Client(gateway[0] + "/mcp") as left, Client(gateway[0] + "/mcp") as right:
        identities = await asyncio.gather(left.call_tool("p0_identity"), right.call_tool("p0_identity"))
        for result in identities:
            data = tool_data(result)
            identity = data["instance_id"] if isinstance(data, dict) else data
            assert identity == body["instance_id"]
        names = {tool.name for tool in await left.list_tools()}
        assert {"p0_identity", "p0_echo", "p0_increment"} <= names


@pytest.mark.asyncio
async def test_concurrent_increments_are_shared_and_do_not_lose_updates(gateway):
    async with Client(gateway[0] + "/mcp") as left, Client(gateway[0] + "/mcp") as right:
        first = tool_data(await left.call_tool("p0_increment"))
        assert first["value"] == 1
        amounts = list(range(1, 25))
        results = await asyncio.gather(*[
            (left if i % 2 else right).call_tool("p0_increment", {"amount": amount})
            for i, amount in enumerate(amounts)
        ])
        values = [tool_data(result)["value"] for result in results]
        assert len(set(values)) == len(values), "Two successful increments returned the same total"
        final = tool_data(await right.call_tool("p0_increment", {"amount": 1}))
        assert final["value"] == 2 + sum(amounts)


@pytest.mark.asyncio
async def test_concurrent_request_parameters_and_results_do_not_mix(gateway):
    async with Client(gateway[0] + "/mcp") as left, Client(gateway[0] + "/mcp") as right:
        requests = [
            {"message": f"message-{i}-汉字-🧪", "caller_tag": f"client-{i % 2}-request-{i}"}
            for i in range(32)
        ]
        results = await asyncio.gather(*[
            (left if i % 2 else right).call_tool("p0_echo", request)
            for i, request in enumerate(requests)
        ])
        for expected, actual in zip(requests, results, strict=True):
            data = tool_data(actual)
            assert data["message"] == expected["message"]
            assert data["caller_tag"] == expected["caller_tag"]


@pytest.mark.asyncio
async def test_disable_filters_tools_and_rejects_cached_execution(gateway, admin):
    async with Client(gateway[0] + "/mcp") as cached, Client(gateway[0] + "/mcp") as other:
        assert "p0_echo" in {tool.name for tool in await cached.list_tools()}
        assert (await admin.put("/api/v1/tools/p0_echo", json={"enabled": False})).is_success
        for client in (cached, other):
            assert "p0_echo" not in {tool.name for tool in await client.list_tools()}
            with pytest.raises(Exception):
                await client.call_tool("p0_echo", {"message": "cached call", "caller_tag": "old-session"})
        assert (await admin.get("/health")).json()["status"] == "ok"
        assert (await admin.put("/api/v1/tools/p0_echo", json={"enabled": True})).is_success
        assert "p0_echo" in {tool.name for tool in await cached.list_tools()}
        assert tool_data(await cached.call_tool("p0_echo", {"message": "enabled again", "caller_tag": "old-session"}))["message"] == "enabled again"


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [{}, {"enabled": None}, {"enabled": "false"}, {"enabled": 0}, {"enabled": []}])
async def test_admin_rejects_non_boolean_input(admin, payload):
    response = await admin.put("/api/v1/tools/p0_echo", json=payload)
    assert 400 <= response.status_code < 500


@pytest.mark.asyncio
@pytest.mark.parametrize("arguments", [{"amount": 0}, {"amount": -1}, {"amount": 1.5}, {"amount": "2"}, {"amount": True}])
async def test_increment_rejects_invalid_inputs_without_changing_state(gateway, arguments):
    async with Client(gateway[0] + "/mcp") as client:
        before = tool_data(await client.call_tool("p0_increment"))["value"]
        with pytest.raises(Exception):
            await client.call_tool("p0_increment", arguments)
        after = tool_data(await client.call_tool("p0_increment"))["value"]
        assert after == before + 1


@pytest.mark.asyncio
@pytest.mark.parametrize("arguments", [{"message": 3, "caller_tag": "tag"}, {"message": "x"}, {"message": "x", "caller_tag": None}])
async def test_echo_rejects_invalid_inputs(gateway, arguments):
    async with Client(gateway[0] + "/mcp") as client:
        with pytest.raises(Exception):
            await client.call_tool("p0_echo", arguments)


@pytest.mark.asyncio
async def test_controlled_upstream_is_discoverable_and_callable(gateway):
    """The upstream fixture's tool name is intentionally not prescribed by P0."""
    async with Client(gateway[0] + "/mcp") as client:
        tools = await client.list_tools()
        upstream = [tool for tool in tools if tool.name not in {"p0_identity", "p0_echo", "p0_increment"}]
        assert upstream, "P0 requires at least one controlled upstream FastMCP fixture"
        tool = upstream[0]
        args = schema_probe(tool.input_schema)
        result = await client.call_tool(tool.name, args)
        assert not getattr(result, "is_error", False)


def schema_probe(schema):
    """Generate a small valid input from the upstream's public JSON schema."""
    if "default" in schema:
        return schema["default"]
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    if "anyOf" in schema:
        return schema_probe(next(item for item in schema["anyOf"] if item.get("type") != "null"))
    kind = schema.get("type", "object")
    if kind == "object":
        return {key: schema_probe(schema["properties"][key]) for key in schema.get("required", [])}
    if kind == "string":
        return "independent-upstream-probe"
    if kind in {"integer", "number"}:
        return max(1, schema.get("minimum", 1))
    if kind == "boolean":
        return True
    if kind == "array":
        return [schema_probe(schema.get("items", {"type": "string"})) for _ in range(schema.get("minItems", 0))]
    raise AssertionError(f"Upstream fixture has an unsupported public probe schema: {schema!r}")

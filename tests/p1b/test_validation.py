from __future__ import annotations

from copy import deepcopy

import pytest

from .helpers import create, error_response


INVALID_CREATE = [
    {}, {"name": "x"}, {"type": "tool"},
    {"type": "database", "name": "x"},
    {"type": "tool", "name": "   "},
    {"type": "tool", "name": "x" * 81},
    {"type": "tool", "name": 123},
    {"type": "tool", "name": None},
    {"type": "tool", "name": "x", "description": "d" * 501},
    {"type": "tool", "name": "x", "description": 123},
    *[{"type": "tool", "name": "x", "enabled": value}
      for value in (0, 1, "true", "false", None, [], {})],
    {"type": "api", "name": "x", "capabilities": ["generate", "generate"]},
    {"type": "api", "name": "x", "capabilities": ["embedding"]},
    {"type": "api", "name": "x", "capabilities": "embed"},
    {"type": "api", "name": "x", "capabilities": [None]},
    *[{"type": kind, "name": "x", "capabilities": ["embed"]}
      for kind in ("mcp", "skill", "tool")],
    *[{"type": "api", "name": "x", "credential_ref": value}
      for value in ("", " ", "a/b", "a:b", "a" * 129, 123, {"token": "VALUE_SENTINEL"})],
    *[{"type": "tool", "name": "x", key: value}
      for key, value in (
          ("id", "VALUE_SENTINEL"), ("version", 1), ("status", "ready"),
          ("config", {"nested": {"token": "VALUE_SENTINEL"}}),
          ("url", "https://VALUE_SENTINEL.example"),
          ("command", "VALUE_SENTINEL"), ("api_key", "VALUE_SENTINEL"),
          ("secret", "VALUE_SENTINEL"), ("token", "VALUE_SENTINEL"),
      )],
]


@pytest.mark.parametrize("payload", INVALID_CREATE)
def test_invalid_create_is_rejected_without_partial_write_or_echo(client, payload):
    response = client.post("/api/v1/resources", json=payload)
    error_response(response, 422, "validation_error", forbidden=("VALUE_SENTINEL",))
    assert client.get("/api/v1/resources").json() == {"items": []}


INVALID_PATCH = [
    {}, {"changes": {"name": "x"}}, {"expected_version": 1},
    {"expected_version": 1, "changes": {}},
    *[{"expected_version": value, "changes": {"name": "x"}}
      for value in (True, False, 0, -1, 1.0, "1", None)],
    {"expected_version": 1, "changes": {"type": "api"}},
    {"expected_version": 1, "changes": {"version": 2}},
    {"expected_version": 1, "changes": {"status": "running"}},
    {"expected_version": 1, "changes": {"name": "safe", "enabled": "true"}},
    {"expected_version": 1, "changes": {"name": "safe", "description": "d" * 501}},
    {"expected_version": 1, "changes": {"name": " "}},
    {"expected_version": 1, "changes": {"capabilities": ["embed"]}},
    {"expected_version": 1, "changes": {"credential_ref": "a/b"}},
    {"expected_version": 1, "changes": {"token": "VALUE_SENTINEL"}},
    {"expected_version": 1, "changes": {"config": {"token": "VALUE_SENTINEL"}}},
    {"expected_version": 1, "changes": {"name": "x"}, "token": "VALUE_SENTINEL"},
]


@pytest.mark.parametrize("payload", INVALID_PATCH)
def test_invalid_patch_is_atomic_and_does_not_increment_version(client, payload):
    item = create(client)
    url = f"/api/v1/resources/{item['id']}"
    response = client.patch(url, json=payload)
    error_response(response, 422, "validation_error", forbidden=("VALUE_SENTINEL",))
    assert client.get(url).json() == item


@pytest.mark.parametrize("value", [None, "true", "false", "0", "-1", "1.0", "abc"])
def test_delete_requires_a_positive_integer_query_version(client, value):
    item = create(client)
    url = f"/api/v1/resources/{item['id']}"
    params = {} if value is None else {"expected_version": value}
    error_response(client.delete(url, params=params), 422, "validation_error")
    assert client.get(url).json() == item


def test_malformed_json_never_echoes_input(client):
    response = client.post(
        "/api/v1/resources", content=b'{"token":"MALFORMED_SECRET_SENTINEL",',
        headers={"Content-Type": "application/json"},
    )
    error_response(response, 422, "validation_error", forbidden=("MALFORMED_SECRET_SENTINEL",))


def test_limits_and_all_model_capabilities_are_accepted(client):
    item = create(
        client, type="api", name="n" * 80, description="d" * 500,
        credential_ref="r" * 128,
        capabilities=["generate", "decide", "embed", "rerank"], enabled=True,
    )
    assert set(item["capabilities"]) == {"generate", "decide", "embed", "rerank"}


@pytest.mark.parametrize("payload", [
    {"type": "tool", "name": " "},
    {"type": "tool", "name": "x", "enabled": 1},
    {"type": "api", "name": "x", "capabilities": ["embed", "embed"]},
    {"type": "tool", "name": "x", "capabilities": ["decide"]},
    {"type": "api", "name": "x", "credential_ref": "secret/value"},
    {"type": "tool", "name": "x", "config": {"token": "VALUE_SENTINEL"}},
])
def test_registry_itself_rejects_invalid_create(runtime, hub_error, payload):
    with pytest.raises(hub_error):
        runtime.registry.create(deepcopy(payload))
    assert runtime.registry.list() == []


@pytest.mark.parametrize("expected,changes", [
    (True, {"name": "changed"}), (0, {"name": "changed"}),
    ("1", {"name": "changed"}), (1.0, {"name": "changed"}),
    (1, {}), (1, {"enabled": "true"}), (1, {"version": 2}),
    (1, {"name": "changed", "token": "VALUE_SENTINEL"}),
])
def test_registry_itself_rejects_invalid_update_atomically(runtime, hub_error, expected, changes):
    item = runtime.registry.create({"type": "tool", "name": "original"})
    with pytest.raises(hub_error):
        runtime.registry.update(item["id"], expected, changes)
    assert runtime.registry.get(item["id"]) == item


@pytest.mark.parametrize("version", [True, False, 0, -1, "1", 1.0])
def test_registry_itself_rejects_noninteger_delete_version(runtime, hub_error, version):
    item = runtime.registry.create({"type": "tool", "name": "original"})
    with pytest.raises(hub_error):
        runtime.registry.delete(item["id"], version)
    assert runtime.registry.get(item["id"]) == item

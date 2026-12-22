"""Freeze the NUL-name validation regression before its implementation fix."""

from __future__ import annotations

import pytest

from .helpers import create, error_response, resource


NUL_NAMES = [
    "\x00", "\x00accepted", "accepted\x00", "ac\x00cepted", "\x00accepted\x00", " \x00 ",
]
NUL_NAME_IDS = ["only", "leading", "trailing", "embedded", "both_ends", "trimmed"]


@pytest.mark.parametrize("name", NUL_NAMES, ids=NUL_NAME_IDS)
def test_http_create_rejects_nul_names_without_persisting(client, name):
    response = client.post("/api/v1/resources", json={"type": "tool", "name": name})
    error_response(response, 422, "validation_error", forbidden=("\\u0000",))
    assert client.get("/api/v1/resources").json() == {"items": []}


@pytest.mark.parametrize("name", NUL_NAMES, ids=NUL_NAME_IDS)
def test_http_update_rejects_nul_names_without_partial_write_or_version_change(client, name):
    item = create(client, name="Original name", description="Original description")
    url = f"/api/v1/resources/{item['id']}"
    response = client.patch(
        url,
        json={
            "expected_version": 1,
            "changes": {"name": name, "description": "must not be saved in part", "enabled": True},
        },
    )
    error_response(response, 422, "validation_error", forbidden=("\\u0000",))
    assert client.get(url).json() == item
    assert client.get("/api/v1/resources").json() == {"items": [item]}


@pytest.mark.parametrize("name", NUL_NAMES, ids=NUL_NAME_IDS)
def test_registry_create_rejects_nul_names_as_validation_error(runtime, hub_error, name):
    with pytest.raises(hub_error) as caught:
        runtime.registry.create({"type": "tool", "name": name})
    assert caught.value.code == "validation_error"
    assert caught.value.status_code == 422
    assert runtime.registry.list() == []


@pytest.mark.parametrize("name", NUL_NAMES, ids=NUL_NAME_IDS)
def test_registry_update_rejects_nul_names_atomically(runtime, hub_error, name):
    item = runtime.registry.create({"type": "tool", "name": "Original name", "description": "Original description"})
    with pytest.raises(hub_error) as caught:
        runtime.registry.update(
            item["id"], 1, {"name": name, "description": "must not be saved in part", "enabled": True}
        )
    assert caught.value.code == "validation_error"
    assert caught.value.status_code == 422
    assert runtime.registry.get(item["id"]) == item
    assert runtime.registry.list() == [item]


def test_http_ordinary_chinese_names_still_support_create_and_update(client):
    item = create(client, name="  普通中文名称  ")
    assert item["name"] == "普通中文名称"
    response = client.patch(
        f"/api/v1/resources/{item['id']}",
        json={"expected_version": 1, "changes": {"name": "  更新后的中文名称  "}},
    )
    assert response.status_code == 200
    assert resource(response.json(), version=2)["name"] == "更新后的中文名称"


def test_registry_ordinary_chinese_names_still_support_create_and_update(runtime):
    item = runtime.registry.create({"type": "tool", "name": "  普通中文名称  "})
    assert resource(item, version=1)["name"] == "普通中文名称"
    updated = runtime.registry.update(item["id"], 1, {"name": "  更新后的中文名称  "})
    assert resource(updated, version=2)["name"] == "更新后的中文名称"
    assert runtime.registry.get(item["id"]) == updated

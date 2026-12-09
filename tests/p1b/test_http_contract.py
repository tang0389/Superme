from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from .helpers import create, error_response, request_id, resource


def test_health_readiness_and_factory_does_not_acquire_lock(app_factory, data_dir):
    first = app_factory(data_dir)
    second = app_factory(data_dir)
    assert first.state.runtime is not second.state.runtime
    assert not first.state.runtime.started
    assert first.state.runtime.instance_id != second.state.runtime.instance_id
    with TestClient(first, base_url="http://localhost") as active:
        health = active.get("/health")
        assert health.status_code == 200
        assert health.json() == {
            "status": "ok", "instance_id": first.state.runtime.instance_id
        }
        request_id(health)
        ready = active.get("/ready")
        assert ready.status_code == 200
        assert ready.json() == {
            "status": "ready", "instance_id": first.state.runtime.instance_id,
            "schema_version": 21,
        }
        request_id(ready)
        assert first.state.runtime.started
    assert not first.state.runtime.started
    # A client outside the lifespan exercises the not-started public behavior.
    with TestClient(second, base_url="http://localhost") as active:
        assert active.get("/ready").status_code == 200
    inactive = TestClient(second, base_url="http://localhost")
    try:
        ready = inactive.get("/ready")
        assert ready.status_code == 503
        assert ready.json()["status"] == "not_ready"
        request_id(ready)
        assert inactive.get("/health").json()["status"] == "ok"
        error_response(inactive.get("/api/v1/resources"), 503, "not_ready")
        error_response(
            inactive.post("/api/v1/resources", json={"type": "tool", "name": "x"}),
            503, "not_ready",
        )
    finally:
        inactive.close()


def test_settings_are_public_safe_values(client):
    response = client.get("/api/v1/settings")
    assert response.status_code == 200
    assert response.json() == {
        "schema_version": 1, "host": "127.0.0.1", "port": 8766,
        "log_level": "INFO",
    }
    request_id(response)


@pytest.mark.parametrize("kind", ["mcp", "skill", "api", "tool"])
def test_each_resource_type_is_registration_only(client, kind):
    item = create(client, type=kind, name="  中文 fixture  ")
    assert item["name"] == "中文 fixture"
    assert item["description"] == ""
    assert item["enabled"] is False
    assert item["capabilities"] == []
    assert item["credential_ref"] is None
    response = client.get(f"/api/v1/resources/{item['id']}")
    assert response.status_code == 200
    assert response.json() == item
    request_id(response)


@pytest.mark.parametrize("capability", ["generate", "decide", "embed", "rerank"])
def test_model_capability_can_be_registered_independently(client, capability):
    item = create(
        client, type="api", capabilities=[capability], credential_ref="fixture.ref-1"
    )
    assert item["capabilities"] == [capability]
    assert item["credential_ref"] == "fixture.ref-1"
    assert item["status"] == "unconfigured"
    response = client.patch(
        f"/api/v1/resources/{item['id']}",
        json={"expected_version": 1, "changes": {"enabled": True}},
    )
    assert response.status_code == 200
    changed = resource(response.json(), version=2)
    assert changed["enabled"] is True
    assert changed["capabilities"] == [capability]


def test_full_patch_and_delete_version_rules(client):
    item = create(client)
    url = f"/api/v1/resources/{item['id']}"
    changes = {
        "name": " updated ", "description": "updated description", "enabled": True,
        "credential_ref": "local.fixture_1", "capabilities": [],
    }
    response = client.patch(url, json={"expected_version": 1, "changes": changes})
    assert response.status_code == 200
    changed = resource(response.json(), version=2)
    assert changed["name"] == "updated"
    assert changed["created_at"] == item["created_at"]
    assert changed["updated_at"] >= item["updated_at"]
    error_response(
        client.patch(url, json={"expected_version": 1, "changes": {"enabled": False}}),
        409, "version_conflict",
    )
    error_response(client.delete(url, params={"expected_version": 1}), 409, "version_conflict")
    assert client.get(url).json() == changed
    response = client.patch(
        url, json={"expected_version": 2, "changes": {"enabled": False, "credential_ref": None}}
    )
    assert response.status_code == 200
    final = resource(response.json(), version=3)
    assert final["enabled"] is False
    assert final["credential_ref"] is None
    deleted = client.delete(url, params={"expected_version": 3})
    assert deleted.status_code == 204
    assert deleted.content == b""
    request_id(deleted)
    error_response(client.get(url), 404, "not_found")
    error_response(client.delete(url, params={"expected_version": 3}), 404, "not_found")
    assert client.get("/api/v1/resources").json() == {"items": []}


def test_list_is_stably_sorted(client):
    for name in ("z", "a", "m", "a"):
        create(client, name=name)
    response = client.get("/api/v1/resources")
    assert response.status_code == 200
    request_id(response)
    assert set(response.json()) == {"items"}
    items = response.json()["items"]
    assert len(items) == 4
    assert items == sorted(items, key=lambda row: (row["created_at"], row["id"]))
    assert client.get("/api/v1/resources").json()["items"] == items


def test_http_persists_to_real_sqlite_across_app_instances(app_factory, data_dir):
    first = app_factory(data_dir)
    with TestClient(first, base_url="http://localhost") as client:
        keep = create(client, type="api", name="durable fixture", capabilities=["rerank"])
        removed = create(client, name="remove fixture")
        response = client.patch(
            f"/api/v1/resources/{keep['id']}",
            json={"expected_version": 1, "changes": {"enabled": True}},
        )
        assert response.status_code == 200
        keep = response.json()
        assert client.delete(
            f"/api/v1/resources/{removed['id']}", params={"expected_version": 1}
        ).status_code == 204
    database = data_dir / "state/superme.sqlite"
    assert database.read_bytes().startswith(b"SQLite format 3\x00")
    with sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (21,)
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        # Discover tables; do not couple tests to implementation table/column names.
        tables = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        rows = []
        for (name,) in tables:
            quoted = '"' + name.replace('"', '""') + '"'
            rows.extend(connection.execute(f"SELECT * FROM {quoted}").fetchall())
        assert any("durable fixture" in str(row) for row in rows)
    second = app_factory(data_dir)
    with TestClient(second, base_url="http://localhost") as client:
        assert second.state.runtime.instance_id != first.state.runtime.instance_id
        assert client.get(f"/api/v1/resources/{keep['id']}").json() == keep
        assert client.get("/api/v1/resources").json() == {"items": [keep]}
        error_response(client.get(f"/api/v1/resources/{removed['id']}"), 404, "not_found")


def test_http_compare_and_swap_has_one_winner(client):
    item = create(client)
    url = f"/api/v1/resources/{item['id']}"
    barrier = threading.Barrier(8)

    def update(index):
        barrier.wait(timeout=10)
        response = client.patch(
            url, json={"expected_version": 1, "changes": {"name": f"winner {index}"}}
        )
        return index, response

    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(update, range(8)))
    winners = [(index, response) for index, response in responses if response.status_code == 200]
    assert len(winners) == 1, [(index, r.status_code) for index, r in responses]
    for _, response in responses:
        if response.status_code != 200:
            error_response(response, 409, "version_conflict")
    saved = resource(client.get(url).json(), version=2)
    assert saved["name"] == f"winner {winners[0][0]}"


def test_unknown_resources_use_uniform_errors(client):
    url = f"/api/v1/resources/{uuid4()}"
    error_response(client.get(url), 404, "not_found")
    error_response(
        client.patch(url, json={"expected_version": 1, "changes": {"name": "x"}}),
        404, "not_found",
    )
    error_response(client.delete(url, params={"expected_version": 1}), 404, "not_found")


def test_http_calls_public_registry_in_worker_thread(client, monkeypatch):
    runtime = client.app.state.runtime
    original = runtime.registry.list
    calls = []

    def controlled_list():
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            calls.append("thread_without_event_loop")
        else:
            calls.append("event_loop_thread")
        return original()

    monkeypatch.setattr(runtime.registry, "list", controlled_list)
    assert client.get("/api/v1/resources").status_code == 200
    assert calls == ["thread_without_event_loop"]


def test_request_id_is_fresh_and_does_not_trust_client(client):
    supplied = str(uuid4())
    identities = [
        request_id(client.get("/health", headers={"X-Request-ID": supplied}))
        for _ in range(3)
    ]
    assert supplied not in identities
    assert len(set(identities)) == 3

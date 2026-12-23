from __future__ import annotations

import json
import os
import socket
import subprocess
from uuid import UUID, uuid4

import pytest

from .helpers import create, error_response, log_records, request_id


@pytest.mark.parametrize("host", [
    "localhost", "localhost:8766", "127.0.0.1", "127.0.0.1:8766", "[::1]", "[::1]:8766",
])
def test_loopback_hosts_are_accepted(client, host):
    response = client.get("/health", headers={"Host": host})
    assert response.status_code == 200
    request_id(response)


@pytest.mark.parametrize("host", [
    "evil.example", "localhost.evil.example", "127.0.0.1.evil.example",
    "127.0.0.2", "0.0.0.0", "localhost.", "user@localhost", "",
])
def test_other_hosts_receive_safe_uniform_error(client, host):
    response = client.get("/health", headers={"Host": host})
    error_response(response, 400, forbidden=("evil.example", "user@localhost"))


@pytest.mark.parametrize("origin", [
    None, "http://127.0.0.1:8766", "http://127.0.0.1:5173", "http://localhost:5173",
])
def test_missing_same_origin_and_development_origins_are_accepted(client, origin):
    headers = {} if origin is None else {"Origin": origin}
    response = client.get("/api/v1/resources", headers=headers)
    assert response.status_code == 200
    assert response.headers.get("Access-Control-Allow-Origin") != "*"
    request_id(response)


@pytest.mark.parametrize("origin", [
    "null", "https://evil.example", "http://localhost:9999",
    "https://127.0.0.1:8766", "https://localhost:5173", "http://localhost.evil.example:5173",
    "http://localhost:5173@evil.example", "http://127.0.0.1:5173.evil.example", "",
])
def test_cross_origin_management_is_refused_before_writing(client, origin):
    response = client.post(
        "/api/v1/resources", json={"type": "tool", "name": "must not persist"},
        headers={"Origin": origin},
    )
    error_response(response, 403, forbidden=("evil.example",))
    assert response.headers.get("Access-Control-Allow-Origin") != "*"
    assert client.get("/api/v1/resources").json() == {"items": []}


def test_same_origin_uses_the_request_authority(client):
    response = client.get(
        "/api/v1/resources",
        headers={"Host": "localhost:9001", "Origin": "http://localhost:9001"},
    )
    assert response.status_code == 200
    error_response(client.get(
        "/api/v1/resources",
        headers={"Host": "localhost:9001", "Origin": "http://127.0.0.1:9001"},
    ), 403)


def test_public_hub_error_is_wrapped_with_generated_request_id(client, monkeypatch, hub_error):
    def fail():
        raise hub_error("controlled_error", "Controlled failure", status_code=409)

    monkeypatch.setattr(client.app.state.runtime.registry, "list", fail)
    body = error_response(client.get("/api/v1/resources"), 409, "controlled_error")
    assert body["error"]["message"] == "Controlled failure"


def test_internal_error_is_safe_but_has_correlated_server_diagnostic(
    client, monkeypatch, data_dir
):
    secret = "RAW_EXCEPTION_SECRET_SENTINEL"

    def fail():
        raise RuntimeError(secret)

    monkeypatch.setattr(client.app.state.runtime.registry, "list", fail)
    response = client.get("/api/v1/resources")
    error_response(
        response, 500, "internal_error", forbidden=(secret, "Traceback", "RuntimeError")
    )
    identity = request_id(response)
    client.app.state.runtime.close()
    _, records = log_records(data_dir)
    serialized = json.dumps(records)
    assert secret not in serialized
    correlated = [record for record in records if record.get("request_id") == identity]
    assert correlated, "The server must retain a diagnostic linked to the failed request"
    assert "RuntimeError" in json.dumps(correlated)


def test_request_logs_use_route_templates_and_never_capture_user_values(client, data_dir):
    sentinels = [
        "BODY_NAME_SENTINEL", "BODY_DESCRIPTION_SENTINEL", "CREDENTIAL_REF_SENTINEL",
        "QUERY_SECRET_SENTINEL", "AUTHORIZATION_SECRET_SENTINEL", "COOKIE_SECRET_SENTINEL",
        "UNKNOWN_PATH_SECRET_SENTINEL", "VALIDATION_SECRET_SENTINEL", "UNTRUSTED_ID_SENTINEL",
    ]
    response = client.post(
        "/api/v1/resources?token=QUERY_SECRET_SENTINEL",
        json={
            "type": "api", "name": sentinels[0], "description": sentinels[1],
            "credential_ref": sentinels[2], "capabilities": ["embed"],
        },
        headers={
            "Authorization": "Bearer AUTHORIZATION_SECRET_SENTINEL",
            "Cookie": "token=COOKIE_SECRET_SENTINEL", "X-Request-ID": sentinels[-1],
        },
    )
    assert response.status_code == 201
    item = response.json()
    fetched = client.get(f"/api/v1/resources/{item['id']}?secret=QUERY_SECRET_SENTINEL")
    assert fetched.status_code == 200
    unknown = client.get("/UNKNOWN_PATH_SECRET_SENTINEL?secret=QUERY_SECRET_SENTINEL")
    error_response(unknown, 404)
    error_response(client.post(
        "/api/v1/resources", json={"type": "tool", "name": "x", "token": sentinels[-2]}
    ), 422, "validation_error")
    instance = client.app.state.runtime.instance_id
    client.app.state.runtime.close()
    files, records = log_records(data_dir)
    assert files and records
    raw = "\n".join(path.read_text(encoding="utf-8") for path in files)
    for sentinel in sentinels:
        assert sentinel not in raw
    assert item["id"] not in raw, "Path parameters must not be copied into access logs"
    matched = [record for record in records if record.get("request_id") == request_id(fetched)]
    assert matched
    # The contract fixes semantic fields, but not their spelling for time/status/duration.
    access = next(record for record in matched if any(k in record for k in ("method",)))
    assert access["method"] == "GET"
    assert access["instance_id"] == instance
    assert isinstance(access.get("event"), str) and access["event"]
    assert any(access.get(key) for key in ("time", "timestamp", "ts"))
    assert any(access.get(key) for key in ("level", "levelname", "severity"))
    route = next((access[key] for key in ("route", "route_template") if key in access), None)
    assert isinstance(route, str) and "{" in route and "}" in route
    assert "/api/v1/resources/" in route
    assert next((access[key] for key in ("status_code", "status") if key in access), None) == 200
    elapsed = next((access[key] for key in (
        "duration_ms", "elapsed_ms", "elapsed", "duration", "latency_ms"
    ) if key in access), None)
    assert isinstance(elapsed, (int, float)) and elapsed >= 0
    unknown_records = [
        record for record in records if record.get("request_id") == request_id(unknown)
    ]
    assert unknown_records
    assert any(any(key in record for key in ("route", "route_template")) for record in unknown_records)


def test_log_rotation_bounds_size_and_retains_exactly_three_backups(runtime, data_dir):
    # Use fixed diagnostic vocabulary and legal metadata. The byte count comes
    # from actual writes, so sanitizing optional fields cannot fake the load.
    active = data_dir / "logs/hub.jsonl"
    initial_id = str(UUID(int=1))
    final_id = None
    rotations = 0
    written = 0
    fixed_frames = [
        {"file": "p1b_rotation_probe.py", "function": "fixed_diagnostic_frame", "line": 1}
        for _ in range(20)
    ]
    for index in range(50_000):
        before = active.stat().st_size
        final_id = str(UUID(int=index + 1))
        runtime.log(
            "http_error", request_id=final_id, method="GET", route="/health",
            status_code=500, duration_ms=0, error_type="P1bRotationProbe", stack=fixed_frames,
        )
        after = active.stat().st_size
        if after < before:
            rotations += 1
            written += after
        else:
            written += after - before
        if rotations >= 4 and written >= 4 * 1024 * 1024:
            break
        if written > 8 * 1024 * 1024:
            pytest.fail("Eight MiB of real diagnostic output did not produce four rotations")
    else:
        pytest.fail("50,000 diagnostic events did not reach the required rotation load")
    runtime.close()
    files, records = log_records(data_dir)
    assert (data_dir / "logs/hub.jsonl").is_file()
    assert len(files) == 4, [path.name for path in files]
    assert all(0 < path.stat().st_size <= 1024 * 1024 for path in files)
    assert any(record.get("request_id") == final_id for record in records)
    assert not any(record.get("request_id") == initial_id for record in records)


def test_registration_cannot_trigger_network_shell_or_process_execution(client, monkeypatch):
    attempts = []

    def forbidden(*args, **kwargs):
        attempts.append("execution")
        raise AssertionError("Registration attempted external execution")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(os, "system", forbidden)
    for kind in ("mcp", "skill", "api", "tool"):
        item = create(client, type=kind, enabled=True)
        response = client.patch(
            f"/api/v1/resources/{item['id']}",
            json={"expected_version": 1, "changes": {"enabled": False}},
        )
        assert response.status_code == 200
    assert attempts == []


def test_a_deleted_or_unwritable_log_never_fails_an_operation(client, data_dir, monkeypatch):
    log = data_dir / "logs/hub.jsonl"
    log.unlink()
    assert client.get("/api/v1/backup").status_code == 200
    assert '"backup_created"' in log.read_text()  # and the file is there again
    for path in log.parent.iterdir():
        path.unlink()
    log.parent.rmdir()
    assert client.get("/api/v1/backup").status_code == 200 and log.is_file()
    log.chmod(0o400)
    stopped = []
    client.app.state.stop_server = lambda: stopped.append(True)
    assert client.get("/api/v1/backup").status_code == 200
    assert client.post("/api/v1/shutdown").status_code == 202 and stopped


def test_the_windows_polling_does_not_fill_the_log(client, data_dir):
    polled = [client.get("/health"), client.get("/api/v1/clients")]
    other = client.get("/api/v1/settings")
    refused = client.get("/health", headers={"Host": "example.com"})
    assert [response.status_code for response in (*polled, other, refused)] == [200, 200, 200, 400]
    client.app.state.runtime.close()
    logged = {record.get("request_id") for record in log_records(data_dir)[1]}
    assert not logged & {request_id(response) for response in polled}
    assert {request_id(other), request_id(refused)} <= logged

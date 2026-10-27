from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path
from uuid import UUID


RESOURCE_FIELDS = {
    "id", "type", "name", "description", "enabled", "capabilities",
    "credential_ref", "version", "status", "created_at", "updated_at",
}
DEFAULT_SETTINGS = (
    "schema_version: 1\nhost: 127.0.0.1\nport: 8766\nlog_level: INFO\n"
)


def request_id(response):
    value = response.headers["X-Request-ID"]
    assert str(UUID(value)) == value
    return value


def error_response(response, status, code=None, forbidden=()):
    assert response.status_code == status, response.text
    identity = request_id(response)
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "request_id"}
    error = body["error"]
    assert isinstance(error["code"], str) and error["code"]
    if code is not None:
        assert error["code"] == code
    assert isinstance(error["message"], str) and 0 < len(error["message"]) <= 240
    assert error["request_id"] == identity
    for marker in forbidden:
        assert marker not in response.text
    return body


def resource(value, *, kind=None, version=None):
    assert set(value) == RESOURCE_FIELDS
    assert str(UUID(value["id"])) == value["id"]
    assert value["type"] in {"mcp", "skill", "api", "tool"}
    if kind is not None:
        assert value["type"] == kind
    assert value["status"] == "unconfigured"
    assert type(value["enabled"]) is bool
    assert type(value["version"]) is int and value["version"] > 0
    if version is not None:
        assert value["version"] == version
    for field in ("created_at", "updated_at"):
        timestamp = datetime.fromisoformat(value[field].replace("Z", "+00:00"))
        assert timestamp.utcoffset() == timedelta(0)
    return value


def create(client, **overrides):
    payload = {"type": "tool", "name": "contract fixture"}
    payload.update(overrides)
    response = client.post("/api/v1/resources", json=payload)
    assert response.status_code == 201, response.text
    request_id(response)
    return resource(response.json(), kind=payload["type"], version=1)


def settings_file(data_dir: Path, content=DEFAULT_SETTINGS):
    path = data_dir / "config/settings.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def log_records(data_dir: Path):
    files = sorted((data_dir / "logs").glob("hub.jsonl*"))
    records = []
    for file in files:
        for line in file.read_text(encoding="utf-8").splitlines():
            value = json.loads(line)
            assert isinstance(value, dict)
            records.append(value)
    return files, records

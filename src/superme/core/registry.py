"""Synchronous resource metadata operations; no executable configuration."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import delete, select, update

from .errors import HubError, validation_error
from .store import SQLiteStore, api_connections, mcp_servers, resources, skills, tools, ui_order


class ResourceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    type: Literal["mcp", "skill", "api", "tool"]
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    enabled: bool = False
    capabilities: list[Literal["generate", "decide", "embed", "rerank"]] = Field(default_factory=list)
    credential_ref: str | None = Field(default=None, max_length=128)

    @field_validator("name", mode="before")
    @classmethod
    def trim_name(cls, value):
        # SQLite length() stops at NUL. Reject it before trimming so every
        # position has the same validation result and no value is rewritten.
        if not isinstance(value, str) or "\x00" in value:
            raise ValueError("Invalid name")
        return value.strip()

    @field_validator("credential_ref")
    @classmethod
    def reference_id(cls, value):
        if value is not None and re.fullmatch(r"[A-Za-z0-9._-]{1,128}", value) is None:
            raise ValueError("Invalid reference")
        return value

    @model_validator(mode="after")
    def capability_rules(self):
        if len(set(self.capabilities)) != len(self.capabilities):
            raise ValueError("Duplicate capability")
        if self.type != "api" and self.capabilities:
            raise ValueError("Unsupported capability")
        return self


def _validate(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise validation_error()
    try:
        return ResourceCreate.model_validate(payload).model_dump()
    except (ValidationError, ValueError, TypeError):
        raise validation_error() from None


def _id(resource_id: str) -> str:
    try:
        if not isinstance(resource_id, str):
            raise ValueError()
        return str(UUID(resource_id))
    except (ValueError, AttributeError, TypeError):
        raise HubError("not_found", "Resource was not found.", 404) from None


def _version(expected_version: int) -> None:
    if type(expected_version) is not int or expected_version < 1:
        raise validation_error()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


class ResourceRegistry:
    def __init__(self, store: SQLiteStore):
        self.store = store

    def _project(self, connection, row) -> dict:
        resource = dict(row)
        server = connection.execute(select(mcp_servers).where(mcp_servers.c.resource_id == resource["id"])).mappings().first()
        if server is not None:
            from .mcp_manager import server_dto
            return server_dto(resource, dict(server))
        api = connection.execute(select(api_connections).where(api_connections.c.resource_id == resource["id"])).mappings().first()
        if api is not None:
            from .api_gateway import connection_dto
            return connection_dto(resource, dict(api))
        skill = connection.execute(select(skills).where(skills.c.resource_id == resource["id"])).mappings().first()
        if skill is not None:
            from .skills import skill_dto
            return skill_dto(resource, dict(skill))
        tool = connection.execute(select(tools).where(tools.c.resource_id == resource["id"])).mappings().first()
        if tool is not None:
            from .tools import tool_dto
            return tool_dto(resource, dict(tool))
        return resource

    def _guard_managed(self, connection, resource_id):
        for table in (mcp_servers, api_connections, skills, tools):
            if connection.execute(select(table.c.resource_id).where(table.c.resource_id == resource_id)).first():
                raise HubError("managed_resource", "Use the dedicated management interface for this resource.", 409)

    def list(self) -> list[dict]:
        with self.store.transaction() as connection:
            rows = connection.execute(select(resources).order_by(resources.c.created_at, resources.c.id))
            return [self._project(connection, row) for row in rows.mappings()]

    def display_order(self) -> dict:
        """v0.30.2 (user 2026-11-19): the order the Resources page shows each list in. Display only: no list Superme returns follows it."""
        with self.store.transaction() as connection:
            return {row.list: row.keys for row in connection.execute(select(ui_order))}

    def set_display_order(self, name: str, keys: list[str]) -> None:
        """Every row of the list (resource ids of a type, or a connection's endpoint names), each once; a list that changed meanwhile
        is refused. Nothing else changes, versions included; the endpoint orders of deleted connections go with any write."""
        with self.store.transaction(write=True) as connection:
            if name.startswith("endpoints:"):
                row = connection.execute(select(api_connections.c.endpoints).where(api_connections.c.resource_id == name[10:])).first()
                if row is None:
                    raise HubError("not_found", "Resource was not found.", 404)
                current = [endpoint["name"] for endpoint in row[0]]
            else:
                current = connection.execute(select(resources.c.id).where(resources.c.type == name)).scalars().all()
            if len(keys) != len(current) or set(keys) != set(current):
                raise HubError("order_conflict", "The list has changed. Refresh it and try again.", 409)
            connection.execute(delete(ui_order).where(ui_order.c.list == name))
            connection.execute(ui_order.insert().values(list=name, keys=keys))
            kept = {f"endpoints:{key}" for key in connection.execute(select(api_connections.c.resource_id)).scalars()}
            connection.execute(delete(ui_order).where(ui_order.c.list.like("endpoints:%"), ui_order.c.list.not_in(kept)))

    def get(self, resource_id: str) -> dict:
        resource_id = _id(resource_id)
        with self.store.transaction() as connection:
            row = connection.execute(select(resources).where(resources.c.id == resource_id)).mappings().first()
            if row is None:
                raise HubError("not_found", "Resource was not found.", 404)
            return self._project(connection, row)

    def create(self, payload: dict) -> dict:
        fields = _validate(payload)
        now = _now()
        row = dict(fields, id=str(uuid4()), version=1, status="unconfigured", created_at=now, updated_at=now)
        with self.store.transaction(write=True) as connection:
            connection.execute(resources.insert().values(**row))
        return row

    def update(self, resource_id: str, expected_version: int, changes: dict) -> dict:
        _version(expected_version)
        resource_id = _id(resource_id)
        allowed = {"name", "description", "enabled", "capabilities", "credential_ref"}
        if not isinstance(changes, dict) or not changes or not set(changes).issubset(allowed):
            raise validation_error()
        with self.store.transaction(write=True) as connection:
            current = connection.execute(select(resources).where(resources.c.id == resource_id)).mappings().first()
            if current is None:
                raise HubError("not_found", "Resource was not found.", 404)
            self._guard_managed(connection, resource_id)
            fields = _validate({key: current[key] for key in ("type", *allowed)} | changes)
            fields.pop("type")
            row = connection.execute(
                update(resources)
                .where(resources.c.id == resource_id, resources.c.version == expected_version)
                .values(**fields, version=resources.c.version + 1, updated_at=_now())
                .returning(*resources.c)
            ).mappings().first()
            if row is None:
                raise HubError("version_conflict", "Resource version has changed.", 409)
            return dict(row)

    def delete(self, resource_id: str, expected_version: int) -> None:
        _version(expected_version)
        resource_id = _id(resource_id)
        with self.store.transaction(write=True) as connection:
            self._guard_managed(connection, resource_id)
            result = connection.execute(
                delete(resources).where(resources.c.id == resource_id, resources.c.version == expected_version)
            )
            if result.rowcount != 1:
                exists = connection.execute(select(resources.c.id).where(resources.c.id == resource_id)).first()
                if exists is None:
                    raise HubError("not_found", "Resource was not found.", 404)
                raise HubError("version_conflict", "Resource version has changed.", 409)

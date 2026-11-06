"""Credential references in SQLite; secret values live only in a keyring backend."""

from __future__ import annotations

from uuid import uuid4

from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError
from sqlalchemy import delete, select, update

from .errors import HubError, validation_error
from .mcp_config import credential_ids, text
from .registry import _id, _now
from .store import api_connections, credentials, mcp_servers, tools

SERVICE = "superme"
MAX_SECRET = 8192


class MemoryKeyring(KeyringBackend):
    """Project-owned in-process backend for development and tests; never persisted."""

    priority = 1.0

    def __init__(self):
        self._values: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self._values.get((service, username))

    def set_password(self, service, username, password):
        self._values[(service, username)] = password

    def delete_password(self, service, username):
        if self._values.pop((service, username), None) is None:
            raise PasswordDeleteError("not found")


def unavailable() -> HubError:
    return HubError("credential_store_unavailable", "Credential store did not keep the secret.", 500)


def credential_dto(row) -> dict:
    return {key: row[key] for key in ("id", "name", "created_at", "updated_at")}


class CredentialStore:
    """Synchronous operations; callers run them off the event loop."""

    def __init__(self, runtime, backend: KeyringBackend):
        self.runtime = runtime
        self.backend = backend

    @property
    def store(self):
        if not self.runtime.started or self.runtime._store is None:
            raise HubError("not_ready", "Backend is not ready.", 503)
        return self.runtime._store

    def write_secret(self, credential_id: str, secret: str) -> None:
        # A backend that silently discards writes (keyring's null backend) must
        # not be reported as a saved credential.
        try:
            self.backend.set_password(SERVICE, credential_id, secret)
            kept = self.backend.get_password(SERVICE, credential_id)
        except Exception:
            raise unavailable() from None
        if kept != secret:
            raise unavailable()

    def forget_secret(self, credential_id: str) -> None:
        try:
            self.backend.delete_password(SERVICE, credential_id)
        except Exception:
            pass

    def _row(self, connection, credential_id: str) -> dict:
        row = connection.execute(select(credentials).where(credentials.c.id == credential_id)).mappings().first()
        if row is None:
            raise HubError("not_found", "Credential was not found.", 404)
        return dict(row)

    def list(self) -> list[dict]:
        with self.store.transaction() as connection:
            rows = connection.execute(select(credentials).order_by(credentials.c.created_at, credentials.c.id))
            return [credential_dto(row) for row in rows.mappings()]

    def exists(self, connection, credential_id: str) -> bool:
        return connection.execute(select(credentials.c.id).where(credentials.c.id == credential_id)).first() is not None

    def create(self, name, secret) -> dict:
        text(name, 80)
        text(secret, MAX_SECRET)
        now = _now()
        row = {"id": str(uuid4()), "name": name.strip(), "created_at": now, "updated_at": now}
        if not row["name"]:
            raise validation_error()
        with self.store.transaction(write=True) as connection:
            connection.execute(credentials.insert().values(**row))
            try:
                self.write_secret(row["id"], secret)
            except HubError:
                self.forget_secret(row["id"])
                raise
        return credential_dto(row)

    def update(self, credential_id: str, name=None, secret=None) -> dict:
        credential_id = _id(credential_id)
        if name is None and secret is None:
            raise validation_error()
        if name is not None:
            text(name, 80)
            name = name.strip()
            if not name:
                raise validation_error()
        if secret is not None:
            text(secret, MAX_SECRET)
        with self.store.transaction(write=True) as connection:
            current = self._row(connection, credential_id)
            values = {"name": current["name"] if name is None else name, "updated_at": _now()}
            row = connection.execute(update(credentials).where(credentials.c.id == credential_id)
                                     .values(**values).returning(*credentials.c)).mappings().first()
            if secret is not None:
                self.write_secret(credential_id, secret)
            return credential_dto(row)

    def delete(self, credential_id: str) -> None:
        credential_id = _id(credential_id)
        with self.store.transaction(write=True) as connection:
            self._row(connection, credential_id)
            used = connection.execute(select(api_connections.c.resource_id)
                                      .where(api_connections.c.credential_id == credential_id)).first()
            if used is not None:
                raise HubError("credential_in_use", "Credential is referenced by an API connection.", 409)
            if any(credential_id in credential_ids(config) for config in connection.execute(select(mcp_servers.c.config)).scalars()):
                raise HubError("credential_in_use", "Credential is referenced by an MCP server.", 409)
            if any(credential_id in credential_ids(config) for config in connection.execute(select(tools.c.config)).scalars()):
                raise HubError("credential_in_use", "Credential is referenced by a Tool.", 409)
            connection.execute(delete(credentials).where(credentials.c.id == credential_id))
        self.forget_secret(credential_id)

    def secret(self, credential_id: str) -> str | None:
        try:
            value = self.backend.get_password(SERVICE, credential_id)
        except Exception:
            return None
        return value if isinstance(value, str) and value else None

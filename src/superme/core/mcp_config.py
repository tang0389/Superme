"""Strict, offline validation of executable MCP configurations."""

from __future__ import annotations

import ipaddress
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from .errors import HubError, validation_error
from .registry import ResourceCreate

MAX_CONFIG_BYTES = 32768
MAX_ARGS = 128
MAX_IMPORT = 32
MAX_EXTRAS = 32
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
_HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,128}")
SECRET_NAME = re.compile(r"key|token|secret|password|passwd|auth|cookie|credential", re.IGNORECASE)
_RESERVED_HEADERS = {"accept", "content-type", "content-length", "host", "mcp-session-id", "mcp-protocol-version", "last-event-id"}


def text(value, maximum: int, *, empty: bool = False) -> str:
    if not isinstance(value, str) or "\x00" in value or len(value) > maximum or (not empty and not value.strip()):
        raise validation_error()
    return value


def metadata_fields(name, description="") -> dict:
    text(name, 80)
    text(description, 500, empty=True)
    try:
        row = ResourceCreate.model_validate({"type": "mcp", "name": name, "description": description})
    except Exception:
        raise validation_error() from None
    return row.model_dump()


def _extras(value, header: bool) -> dict:
    """Env (stdio) or headers (HTTP): name -> plain string, {"credential": id}, a secret typed into the form
    ({"secret": value}, write-only: saved to the keyring) or {"stored": true} (keep this server's saved secret)."""
    if not isinstance(value, dict) or len(value) > MAX_EXTRAS:
        raise validation_error()
    result = {}
    for name, item in value.items():
        if not isinstance(name, str) or not (_HEADER_NAME if header else _ENV_NAME).fullmatch(name):
            raise validation_error()
        if header and name.lower() in _RESERVED_HEADERS:
            raise validation_error()
        if item == {"stored": True}:
            result[name] = item
        elif isinstance(item, dict) and item.keys() == {"secret"}:
            result[name] = {"secret": text(item["secret"], 8192)}
            if header and ("\r" in item["secret"] or "\n" in item["secret"]):
                raise validation_error()
        elif isinstance(item, dict):  # a stored credential, optionally after fixed text such as "Bearer "
            if not {"credential"} <= item.keys() <= {"credential", "prefix"}:
                raise validation_error()
            result[name] = {"credential": text(item["credential"], 64)}
            if item.get("prefix"):
                result[name]["prefix"] = text(item["prefix"], 256)
                if "\r" in item["prefix"] or "\n" in item["prefix"]:
                    raise validation_error()
        else:
            result[name] = text(item, 4096, empty=True)
            if header and ("\r" in item or "\n" in item):
                raise validation_error()
    return result


def _auth(value, headers: dict) -> dict:
    """{"type": "oauth"} with an optional client the user registered: client_id, and client_secret written like a
    header secret ({"secret": ...} write-only, {"credential": id} or {"stored": true})."""
    if (not isinstance(value, dict) or value.get("type") != "oauth" or not value.keys() <= {"type", "client_id", "client_secret"}
            or any(name.lower() == "authorization" for name in headers)):
        raise validation_error()
    result = {"type": "oauth"}
    if "client_id" in value:
        result["client_id"] = text(value["client_id"], 200).strip()
        if not result["client_id"]:
            raise validation_error()
    if "client_secret" in value:
        item = value["client_secret"]
        if "client_id" not in result or not isinstance(item, dict):
            raise validation_error()
        if item == {"stored": True}:
            result["client_secret"] = item
        elif item.keys() == {"secret"}:
            result["client_secret"] = {"secret": text(item["secret"], 4096)}
        elif item.keys() == {"credential"}:
            result["client_secret"] = {"credential": text(item["credential"], 64)}
        else:
            raise validation_error()
    return result


def _secret_items(config: dict) -> dict:
    """Every secret-bearing value of a validated config by its keyring name (the OAuth client secret is oauth:client_secret, a name no header or variable can have)."""
    items = dict(config.get("env") or config.get("headers") or {})
    if isinstance((config.get("auth") or {}).get("client_secret"), dict):
        items["oauth:client_secret"] = config["auth"]["client_secret"]
    return items


def credential_ids(config: dict) -> set[str]:
    """Credentials a validated config refers to."""
    return {item["credential"] for item in _secret_items(config).values() if isinstance(item, dict) and "credential" in item}


def stored_names(config: dict) -> set[str]:
    """Names whose value is this server's own secret in the keyring."""
    return {name for name, item in _secret_items(config).items() if item == {"stored": True}}


def validate_config(value, root: Path) -> dict:
    if not isinstance(value, dict):
        raise validation_error()
    try:
        if len(json.dumps(value, ensure_ascii=False).encode("utf-8")) > MAX_CONFIG_BYTES:
            raise validation_error()
    except (TypeError, ValueError, UnicodeError):
        raise validation_error() from None
    transport = value.get("transport")
    if transport == "stdio":
        if not {"transport", "command"} <= value.keys() or not value.keys() <= {"transport", "command", "args", "cwd", "env"}:
            raise validation_error()
        command = text(value["command"], 2048)
        args = value.get("args", [])
        if not isinstance(args, list) or len(args) > MAX_ARGS:
            raise validation_error()
        args = [text(arg, 4096, empty=True) for arg in args]
        cwd = text(value.get("cwd", str(root)), 4096)
        try:
            path = Path(cwd)
            if not path.is_absolute():
                path = root / path
            path = path.resolve(strict=True)
            if not path.is_relative_to(root) or not path.is_dir():
                raise validation_error()
        except (OSError, ValueError, RuntimeError):
            raise validation_error() from None
        env = _extras(value["env"], header=False) if "env" in value else {}
        return {"transport": transport, "command": command, "args": args, "cwd": str(path), **({"env": env} if env else {})}
    if transport == "streamable-http":
        if not {"transport", "url"} <= value.keys() or not value.keys() <= {"transport", "url", "headers", "auth"}:
            raise validation_error()
        headers = _extras(value["headers"], header=True) if "headers" in value else {}
        auth = _auth(value["auth"], headers) if "auth" in value else None
        return {"transport": transport, "url": validate_url(value["url"]), **({"headers": headers} if headers else {}),
                **({"auth": auth} if auth else {})}
    raise validation_error()


def validate_url(value) -> str:
    """http/https without userinfo, query or fragment; plain http only on loopback."""
    url = text(value, 2048)
    try:
        parsed = urlsplit(url)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.query or parsed.fragment or "?" in url or "#" in url
                or any(character.isspace() or ord(character) < 32 for character in url)):
            raise validation_error()
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise validation_error()
        try:
            loopback = ipaddress.ip_address(parsed.hostname).is_loopback
        except ValueError:
            loopback = parsed.hostname.lower() == "localhost"
        if parsed.scheme != "https" and not loopback:
            raise validation_error()
    except (ValueError, UnicodeError):
        raise validation_error() from None
    return url


def origin(url: str) -> tuple[str, str, int]:
    """Where a request to this address goes: scheme, host and port."""
    parsed = urlsplit(url)
    return parsed.scheme, (parsed.hostname or "").rstrip("."), parsed.port or (443 if parsed.scheme == "https" else 80)


def secret_confirm_required() -> HubError:
    return HubError("secret_confirm_required", "The address has a new host. Confirm that the saved secrets may be sent there.", 422)


def import_document(document, root: Path) -> list[tuple[dict, dict]]:
    if not isinstance(document, dict) or set(document) != {"mcpServers"}:
        raise validation_error()
    entries = document["mcpServers"]
    if not isinstance(entries, dict) or not 1 <= len(entries) <= MAX_IMPORT:
        raise validation_error()
    result = []
    for name, config in entries.items():
        fields = metadata_fields(name)
        if not isinstance(config, dict) or not config.keys() <= {"type", "command", "args", "cwd", "url", "env", "headers"}:
            raise validation_error()
        kind = config.get("type")
        if kind is None:
            kind = "stdio" if "command" in config else "http" if "url" in config else None
        if kind not in {"stdio", "http", "streamable-http"}:
            raise validation_error()
        normalized = {key: item for key, item in config.items() if key != "type"}
        normalized["transport"] = "streamable-http" if kind in {"http", "streamable-http"} else "stdio"
        for key in ("env", "headers"):  # values under secret-looking names go to the keyring, not the database
            if isinstance(normalized.get(key), dict):
                normalized[key] = {name: {"secret": item} if isinstance(item, str) and item.strip() and SECRET_NAME.search(name) else item
                                   for name, item in normalized[key].items()}
        result.append((fields, validate_config(normalized, root)))
    return result

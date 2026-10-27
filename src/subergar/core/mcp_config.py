"""Strict, offline validation of executable MCP configurations."""

from __future__ import annotations

import ipaddress
import json
from pathlib import Path
from urllib.parse import urlsplit

from .errors import validation_error
from .registry import ResourceCreate

MAX_CONFIG_BYTES = 32768
MAX_ARGS = 128
MAX_IMPORT = 32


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
        if not {"transport", "command"} <= value.keys() or not value.keys() <= {"transport", "command", "args", "cwd"}:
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
        return {"transport": transport, "command": command, "args": args, "cwd": str(path)}
    if transport == "streamable-http":
        if set(value) != {"transport", "url"}:
            raise validation_error()
        return {"transport": transport, "url": validate_url(value["url"])}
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


def import_document(document, root: Path) -> list[tuple[dict, dict]]:
    if not isinstance(document, dict) or set(document) != {"mcpServers"}:
        raise validation_error()
    entries = document["mcpServers"]
    if not isinstance(entries, dict) or not 1 <= len(entries) <= MAX_IMPORT:
        raise validation_error()
    result = []
    for name, config in entries.items():
        fields = metadata_fields(name)
        if not isinstance(config, dict) or not config.keys() <= {"type", "command", "args", "cwd", "url"}:
            raise validation_error()
        kind = config.get("type")
        if kind is None:
            kind = "stdio" if "command" in config else "http" if "url" in config else None
        if kind not in {"stdio", "http", "streamable-http"}:
            raise validation_error()
        normalized = {key: item for key, item in config.items() if key != "type"}
        normalized["transport"] = "streamable-http" if kind in {"http", "streamable-http"} else "stdio"
        result.append((fields, validate_config(normalized, root)))
    return result

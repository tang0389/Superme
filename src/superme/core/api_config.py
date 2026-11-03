"""Strict, offline validation of API connection documents."""

from __future__ import annotations

import json
import re

from .errors import validation_error
from .mcp_config import text, validate_url
from .mcp_manager import check_schema

MAX_DOCUMENT_BYTES = 262144
MAX_ENDPOINTS = 32
MAX_HEADERS = 16
METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
CAPABILITIES = frozenset({"generate", "decide", "embed", "rerank", "search", "other"})
RESERVED_HEADERS = frozenset({"authorization", "proxy-authorization", "cookie", "host",
                              "content-length", "transfer-encoding"})
_TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,128}")
CONFIG_FIELDS = ("base_url", "auth", "headers")
FIELDS = frozenset({"name", "description", *CONFIG_FIELDS, "endpoints"})


def _json_size(value) -> int:
    try:
        return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError, UnicodeError):
        raise validation_error() from None


def validate_auth(value) -> dict:
    if not isinstance(value, dict):
        raise validation_error()
    kind = value.get("type")
    if kind == "none":
        if set(value) != {"type"}:
            raise validation_error()
        return {"type": "none"}
    if kind == "bearer":
        if set(value) != {"type", "credential_id"}:
            raise validation_error()
        return {"type": "bearer", "credential_id": text(value["credential_id"], 36)}
    if kind == "header":
        if set(value) != {"type", "name", "credential_id"}:
            raise validation_error()
        name = text(value["name"], 128)
        if _TOKEN.fullmatch(name) is None or name.lower() in RESERVED_HEADERS:
            raise validation_error()
        return {"type": "header", "name": name, "credential_id": text(value["credential_id"], 36)}
    raise validation_error()


def validate_headers(value) -> dict:
    if not isinstance(value, dict) or len(value) > MAX_HEADERS:
        raise validation_error()
    result = {}
    for name, item in value.items():
        if not isinstance(name, str) or _TOKEN.fullmatch(name) is None or name.lower() in RESERVED_HEADERS:
            raise validation_error()
        if name.lower() in {key.lower() for key in result}:
            raise validation_error()
        item = text(item, 1024, empty=True)
        if any(not 32 <= ord(character) <= 126 for character in item):
            raise validation_error()
        result[name] = item
    return result


def schema_from_sample(value, depth: int = 0) -> dict:
    """P9 (user 2026-11-03): an endpoint without an input schema gets one from its sample request, so agents
    send arrays and objects as JSON instead of text. Top-level keys of the sample are required. Nested objects are
    only typed: their keys may be free names (Clef's questions), so the example in the description shows them."""
    if depth > 8:
        return {}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if isinstance(value, str):
        return {"type": "string"}
    if isinstance(value, list):
        return {"type": "array", **({"items": schema_from_sample(value[0], depth + 1)} if value else {})}
    if isinstance(value, dict):
        if depth:
            return {"type": "object"}
        schema = {"type": "object", "properties": {key: schema_from_sample(item, 1) for key, item in value.items()}}
        if value:
            schema["required"] = list(value)
        return schema
    return {}


def validate_endpoint(value) -> dict:
    allowed = {"name", "method", "path", "description", "capability", "input_schema", "sample", "enabled"}
    if not isinstance(value, dict) or not {"name", "method", "path"} <= value.keys() or not value.keys() <= allowed:
        raise validation_error()
    name = text(value["name"], 64).strip()
    if not name:
        raise validation_error()
    method = value["method"]
    if method not in METHODS:
        raise validation_error()
    path = text(value["path"], 512)
    if not path.startswith("/") or any(character.isspace() or ord(character) < 32 for character in path) or "?" in path or "#" in path:
        raise validation_error()
    description = text(value.get("description", ""), 500, empty=True)
    capability = value.get("capability")
    if capability is not None and capability not in CAPABILITIES:
        raise validation_error()
    input_schema = value.get("input_schema")
    if input_schema is not None:
        try:
            check_schema(input_schema)
        except Exception:
            raise validation_error() from None
        local_references_only(input_schema)
    sample = value.get("sample")
    if sample is not None and (not isinstance(sample, dict) or _json_size(sample) > 65536):
        raise validation_error()
    enabled = value.get("enabled", True)
    if type(enabled) is not bool:
        raise validation_error()
    return {"name": name, "method": method, "path": path, "description": description, "capability": capability,
            "input_schema": input_schema, "sample": sample, "enabled": enabled}


def local_references_only(schema) -> None:
    """The Hub never fetches schema documents; only fragment references are accepted."""
    pending = [schema]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            for key, item in node.items():
                if key in {"$ref", "$dynamicRef"} and isinstance(item, str) and not item.startswith("#"):
                    raise validation_error()
                pending.append(item)
        elif isinstance(node, list):
            pending.extend(node)


def validate_endpoints(value) -> list[dict]:
    if not isinstance(value, list) or len(value) > MAX_ENDPOINTS:
        raise validation_error()
    endpoints = [validate_endpoint(item) for item in value]
    if len({endpoint["name"] for endpoint in endpoints}) != len(endpoints):
        raise validation_error()
    return endpoints


def validate_document(value, *, required: bool) -> dict:
    """Return only the submitted fields, each normalized; required adds defaults."""
    if not isinstance(value, dict) or not value.keys() <= FIELDS or _json_size(value) > MAX_DOCUMENT_BYTES:
        raise validation_error()
    if required and not {"name", "base_url", "auth"} <= value.keys():
        raise validation_error()
    if not required and not value:
        raise validation_error()
    result = {}
    if "name" in value or required:
        result["name"] = text(value.get("name"), 80).strip()
        if not result["name"]:
            raise validation_error()
    if "description" in value or required:
        result["description"] = text(value.get("description", ""), 500, empty=True)
    if "base_url" in value:
        result["base_url"] = validate_url(value["base_url"])
    if "auth" in value:
        result["auth"] = validate_auth(value["auth"])
    if "headers" in value or required:
        result["headers"] = validate_headers(value.get("headers", {}))
    if "endpoints" in value or required:
        result["endpoints"] = validate_endpoints(value.get("endpoints", []))
    return result

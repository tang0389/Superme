"""Bounded JSONL diagnostics with an explicit safe-field vocabulary."""

from __future__ import annotations

import json
import math
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from .errors import HubError
from .paths import RuntimePaths


MAX_BYTES = 1024 * 1024
BACKUP_COUNT = 3
_EVENTS = {"runtime_started", "runtime_stopped", "startup_failed", "http_request", "http_error", "api_call", "memory_tool", "library_tool", "skill_tool", "tool_call", "backup_created",
           "shutdown_requested", "memory_index", "client_call", "tool_map_failed",
           "clients_refresh_failed", "auto_backup_failed", "graph_tidy_failed", "mcp_oauth"}
_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT"}
_ROUTES = {
    "/health", "/ready", "/api/v1/settings", "/api/v1/resources",
    "/api/v1/resources/{id}", "/api/v1/resources/{resource_id}", "unknown",
    "/api/v1/mcp/servers", "/api/v1/mcp/servers/{id}", "/api/v1/mcp/import",
    "/api/v1/mcp/servers/{id}/test", "/api/v1/mcp/servers/{id}/tools",
    "/api/v1/mcp/servers/{id}/enabled", "/mcp",
    "/api/v1/mcp/servers/{id}/oauth/start", "/api/v1/mcp/servers/{id}/oauth", "/api/v1/mcp/servers/{id}/oauth/pending", "/oauth/callback",
    "/api/v1/credentials", "/api/v1/credentials/{id}",
    "/api/v1/api/connections", "/api/v1/api/connections/{id}",
    "/api/v1/api/connections/{id}/test", "/api/v1/api/connections/{id}/enabled",
    "/api/v1/skills", "/api/v1/skills/{id}", "/api/v1/skills/{id}/content",
    "/api/v1/skills/{id}/reimport", "/api/v1/skills/{id}/enabled",
    "/api/v1/memory/entries", "/api/v1/memory/entries/{id}", "/api/v1/memory/entries/{id}/history",
    "/api/v1/memory/topics", "/api/v1/memory/topics/{id}",
    "/api/v1/memory/retrieval", "/api/v1/memory/retrieval/semantic",
    "/api/v1/memory/retrieval/ranking", "/api/v1/memory/retrieval/explain", "/api/v1/memory/retrieval/{layer}",
    "/api/v1/memory/retrieval/{layer}/reindex",
    "/api/v1/clients", "/api/v1/clients/{id}", "/api/v1/clients/{id}/enabled", "/api/v1/clients/{id}/activity",
    "/api/v1/onboarding", "/api/v1/onboarding/exports/{kind}", "/api/v1/onboarding/skills.zip",
    "/api/v1/library/folders", "/api/v1/library/folders/{id}", "/api/v1/library/folders/{id}/entries",
    "/api/v1/library/folders/{id}/read", "/api/v1/library/folders/{id}/file", "/api/v1/library/search",
    "/api/v1/tools", "/api/v1/tools/functions", "/api/v1/tools/{id}", "/api/v1/tools/{id}/test", "/api/v1/tools/{id}/enabled",
    "/api/v1/library/graph", "/api/v1/library/graph/map", "/api/v1/library/graph/nodes", "/api/v1/library/graph/search", "/api/v1/library/graph/nodes/{id}", "/api/v1/library/graph/papers",
    "/api/v1/library/graph/attachments/{id}", "/api/v1/library/graph/records/{id}", "/api/v1/library/graph/results/{id}",
    "/api/v1/library/graph/log", "/api/v1/library/graph/relations/{id}",
    "/api/v1/backup", "/api/v1/backup/restore", "/api/v1/backup/restore/result", "/api/v1/storage", "/api/v1/storage/clear", "/api/v1/icons", "/api/v1/shutdown", "/{path:path}",
}
_LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,79}\Z")
_TOOL_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")


def _safe_fields(fields: dict) -> dict:
    result = {}
    request_id = fields.get("request_id")
    if isinstance(request_id, str):
        try:
            result["request_id"] = str(UUID(request_id))
        except ValueError:
            pass
    method = fields.get("method")
    if isinstance(method, str):
        result["method"] = method if method in _METHODS else "OTHER"
    route = fields.get("route", fields.get("route_template"))
    if isinstance(route, str):
        result["route"] = route if route in _ROUTES else "unknown"
    status = fields.get("status_code")
    if type(status) is int and 100 <= status <= 599:
        result["status_code"] = status
    duration = fields.get("duration_ms")
    if type(duration) in (int, float) and math.isfinite(duration) and duration >= 0:
        result["duration_ms"] = round(min(duration, 86400000), 3)
    size = fields.get("bytes")
    if type(size) is int and size >= 0:
        result["bytes"] = size
    error_type = fields.get("error_type")
    if isinstance(error_type, str) and _IDENTIFIER.fullmatch(error_type):
        result["error_type"] = error_type
    resource_id = fields.get("resource_id")
    if isinstance(resource_id, str):
        try:
            result["resource_id"] = str(UUID(resource_id))
        except ValueError:
            pass
    client_id = fields.get("client_id")  # client_call: Activity reads one client's calls by it
    if isinstance(client_id, str):
        try:
            result["client_id"] = str(UUID(client_id))
        except ValueError:
            pass
    endpoint = fields.get("endpoint")
    if isinstance(endpoint, str) and _TOOL_NAME.fullmatch(endpoint):
        result["endpoint"] = endpoint
    status = fields.get("status")
    if isinstance(status, str) and _IDENTIFIER.fullmatch(status):
        result["status"] = status
    for key, maximum in (("client", 64), ("tool", 128)):  # client_call: self-reported names, printable only
        value = fields.get(key)
        if isinstance(value, str) and 0 < len(value) <= maximum and value.isprintable():
            result[key] = value
    step = fields.get("step")  # mcp_oauth
    if step in {"start", "callback", "refresh", "sign_out"}:
        result["step"] = step
    layer = fields.get("layer")  # memory_index
    if layer == "semantic":
        result["layer"] = layer
    count = fields.get("count")
    if type(count) is int and count >= 0:
        result["count"] = count
    stack = fields.get("stack")
    if isinstance(stack, list):
        frames = []
        for frame in stack[-20:]:
            if not isinstance(frame, dict):
                continue
            filename = frame.get("file", frame.get("filename"))
            function = frame.get("function", frame.get("name"))
            line = frame.get("line", frame.get("lineno"))
            if not isinstance(filename, str) or not isinstance(function, str):
                continue
            filename = Path(filename).name
            if re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", filename) is None:
                continue
            if _IDENTIFIER.fullmatch(function) is None or type(line) is not int or line < 1:
                continue
            frames.append({"file": filename, "function": function, "line": line})
        if frames:
            result["stack"] = frames
    return result


class StructuredLogger:
    def __init__(self, paths: RuntimePaths, instance_id: str, log_level: str):
        self.paths = paths
        self.instance_id = instance_id
        self.threshold = _LEVELS[log_level]
        self._mutex = threading.RLock()
        self._closed = False
        paths.validate()
        fd = paths.open_file(paths.log, os.O_WRONLY | os.O_CREAT | os.O_APPEND)
        os.close(fd)

    def emit(self, event: str, **fields) -> None:
        error_event = isinstance(event, str) and event in {"http_error", "startup_failed"}
        level = fields.get("level", "ERROR" if error_event else "INFO")
        if not isinstance(level, str) or level not in _LEVELS:
            level = "INFO"
        if _LEVELS[level] < self.threshold and event != "client_call":  # Activity reads client_call at any log level
            return
        record = {
            "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": level,
            "event": event if isinstance(event, str) and event in _EVENTS else "application_event",
            "instance_id": self.instance_id,
            **_safe_fields(fields),
        }
        content = (json.dumps(record, ensure_ascii=True, separators=(",", ":")) + "\n").encode("utf-8")
        with self._mutex:
            if self._closed:
                return
            self.paths.validate()
            try:
                try:
                    size = self.paths.log.stat().st_size
                except FileNotFoundError:  # deleted while running: start a new file
                    self.paths.log.parent.mkdir(mode=0o700, exist_ok=True)
                    size = 0
                if size + len(content) > MAX_BYTES:
                    self._rotate()
                fd = self.paths.open_file(self.paths.log, os.O_WRONLY | os.O_CREAT | os.O_APPEND)
                try:
                    view = memoryview(content)
                    while view:
                        view = view[os.write(fd, view):]
                finally:
                    os.close(fd)
            except OSError:
                raise HubError("log_error", "Diagnostic log could not be written.", 500) from None

    def records(self, marker: str) -> list[str]:
        """Raw lines containing marker, newest first, read under the write mutex so a rotation cannot interleave."""
        lines: list[str] = []
        with self._mutex:
            for path in [self.paths.log, *(Path(f"{self.paths.log}.{number}") for number in range(1, BACKUP_COUNT + 1))]:
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                lines.extend(line for line in reversed(text.splitlines()) if marker in line)
        return lines

    def _rotate(self) -> None:
        # Validate all destinations before any replacement, including symlinks
        # planted at backup paths that have not been needed yet.
        self.paths.validate()
        oldest = Path(str(self.paths.log) + f".{BACKUP_COUNT}")
        if oldest.exists():
            oldest.unlink()
        for number in range(BACKUP_COUNT - 1, 0, -1):
            source = Path(str(self.paths.log) + f".{number}")
            if source.exists():
                os.replace(source, Path(str(self.paths.log) + f".{number + 1}"))
        os.replace(self.paths.log, Path(str(self.paths.log) + ".1"))

    def close(self) -> None:
        with self._mutex:
            self._closed = True

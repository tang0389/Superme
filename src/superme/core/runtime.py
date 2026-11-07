"""One offline hub runtime per data directory and service lifecycle."""

from __future__ import annotations

import threading
from pathlib import Path
from uuid import uuid4

from .errors import HubError
from .locking import InstanceLock
from .logging import StructuredLogger
from .paths import RuntimePaths
from .registry import ResourceRegistry
from .settings import StartupSettings, load_settings, load_token
from .store import SQLiteStore


class HubRuntime:
    def __init__(self, data_dir: Path):
        self.instance_id = str(uuid4())
        self.started = False
        self.schema_version: int | None = None
        self.settings = StartupSettings()
        self.token: str | None = None
        self.paths = RuntimePaths.from_data_dir(data_dir)
        self._lock = InstanceLock(self.paths)
        self._store: SQLiteStore | None = None
        self._registry: ResourceRegistry | None = None
        self._logger: StructuredLogger | None = None
        self._lifecycle = threading.RLock()

    @property
    def registry(self) -> ResourceRegistry:
        if not self.started or self._registry is None:
            raise HubError("not_ready", "Backend is not ready.", 503)
        return self._registry

    def start(self) -> None:
        with self._lifecycle:
            if self.started:
                return
            try:
                self.paths.prepare()
                self._lock.acquire()
                self.settings = load_settings(self.paths)
                self.token = load_token(self.paths)
                self._store = SQLiteStore(self.paths)
                self.schema_version = self._store.migrate()
                self._logger = StructuredLogger(self.paths, self.instance_id, self.settings.log_level)
                self._registry = ResourceRegistry(self._store)
                self._logger.emit("runtime_started")
                self.started = True
            except BaseException:
                # Preserve the original typed failure, including cancellation.
                self._cleanup()
                raise

    def log_records(self, marker: str) -> list[str]:
        logger = self._logger
        return logger.records(marker) if logger is not None else []

    def log(self, event: str, **safe_fields) -> None:
        logger = self._logger
        if logger is not None:
            logger.emit(event, **safe_fields)

    def _cleanup(self) -> None:
        self.started = False
        self.schema_version = None
        self.token = None
        self._registry = None
        logger, self._logger = self._logger, None
        store, self._store = self._store, None
        try:
            if logger is not None:
                logger.close()
        finally:
            try:
                if store is not None:
                    store.close()
            finally:
                self._lock.close()

    def close(self) -> None:
        with self._lifecycle:
            try:
                if self.started:
                    self.log("runtime_stopped")
            finally:
                self._cleanup()

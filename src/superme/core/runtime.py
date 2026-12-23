"""One offline hub runtime per data directory and service lifecycle."""

from __future__ import annotations

from contextlib import suppress
import threading
from pathlib import Path
from uuid import uuid4

from .client_tokens import ClientTokens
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
        self.client_tokens: ClientTokens | None = None  # open /mcp; one per client export
        self.admin_token: str | None = None  # opens /api; only the web UI and the window have it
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
                self.admin_token = load_token(self.paths)
                self._store = SQLiteStore(self.paths)
                self.schema_version = self._store.migrate()
                self.client_tokens = ClientTokens(self._store)
                with suppress(OSError):  # no longer accepted anywhere, so a leftover file is harmless
                    self.paths.shared_token.unlink(missing_ok=True)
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
        """Diagnostics never decide an operation's outcome: a log that cannot be written loses the record, nothing else."""
        logger = self._logger
        if logger is not None:
            with suppress(HubError):
                logger.emit(event, **safe_fields)

    def _cleanup(self) -> None:
        self.started = False
        self.schema_version = None
        self.client_tokens = self.admin_token = None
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

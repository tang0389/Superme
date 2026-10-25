"""Mem0/Qdrant feasibility probe, restricted to workspace-local offline execution.

Mem0 owns memory content, embeddings, vector queries, and history. This thin
wrapper owns event receipts, exact key=value conflict routing, pin flags, and
deletion suppression. It is not a production cross-store transaction protocol.
"""
from __future__ import annotations

from contextlib import contextmanager
import importlib.metadata
import os
from pathlib import Path
import re
import sqlite3
import sys
import threading

WORKSPACE_BOUNDARY = Path("/Users/me/Desktop/workspace/Subergar")
USER_ID = "subergar-p0-shared-person"
_BUILD_LOCK = threading.RLock()
_OFFLINE_SCOPE = threading.local()
_AUDIT_INSTALLED = False


def _audit_network(event, args):
    if getattr(_OFFLINE_SCOPE, "active", False) and event in {
        "socket.__new__", "socket.connect", "socket.getaddrinfo", "socket.gethostbyname",
        "socket.gethostbyaddr", "socket.bind", "socket.sendto",
    }:
        raise RuntimeError(f"Network access is disabled in the P0 memory probe: {event}")


@contextmanager
def _offline_calls():
    """Fail closed on socket creation/operations in this probe's thread."""
    global _AUDIT_INSTALLED
    with _BUILD_LOCK:
        if not _AUDIT_INSTALLED:
            sys.addaudithook(_audit_network)
            _AUDIT_INSTALLED = True
    previous = getattr(_OFFLINE_SCOPE, "active", False)
    _OFFLINE_SCOPE.active = True
    try:
        yield
    finally:
        _OFFLINE_SCOPE.active = previous


def _validated_directory(state_dir: Path) -> Path:
    boundary = WORKSPACE_BOUNDARY.resolve()
    root = Path(os.environ.get("SUBERGAR_WORKSPACE_ROOT", str(boundary))).resolve()
    if not root.is_relative_to(boundary):
        raise ValueError("SUBERGAR_WORKSPACE_ROOT must stay in the Subergar workspace")
    path = Path(state_dir).expanduser().resolve()
    if not path.is_relative_to(root):
        raise ValueError("state_dir must stay inside SUBERGAR_WORKSPACE_ROOT")
    if path.exists() and not path.is_dir():
        raise ValueError("state_dir must be a directory")
    # Reject stored symlinks before any library can follow one to an external DB.
    # This is a startup check, not protection against an adversary changing paths
    # concurrently; P0 assumes one owner of a local state directory.
    if path.exists():
        for child in path.rglob("*"):
            if child.is_symlink():
                raise ValueError("state_dir must not contain storage symlinks")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _configure_before_import(state_dir: Path):
    paths = {
        "MEM0_DIR": state_dir / "mem0",
        "HF_HOME": state_dir / "cache" / "huggingface",
        "FASTEMBED_CACHE_PATH": state_dir / "cache" / "fastembed",
        "TIKTOKEN_CACHE_DIR": state_dir / "cache" / "tiktoken",
    }
    for key, path in paths.items():
        path.mkdir(parents=True, exist_ok=True)
        os.environ[key] = str(path)
    os.environ["MEM0_TELEMETRY"] = "false"
    os.environ["ANONYMIZED_TELEMETRY"] = "false"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"


def _create_sdk(state_dir: Path):
    """Construct the actual SDK with explicit storage and fixture providers."""
    if importlib.metadata.version("mem0ai") != "2.2.1":
        raise RuntimeError("P0 adapters require reviewed mem0ai==2.2.1")
    # If someone imported Mem0 before this module, reject unsafe inherited import
    # settings instead of pretending changing environment variables fixes them.
    loaded_setup = sys.modules.get("mem0.memory.setup")
    if loaded_setup is not None:
        inherited = Path(loaded_setup.mem0_dir).resolve()
        root = Path(os.environ.get("SUBERGAR_WORKSPACE_ROOT", str(WORKSPACE_BOUNDARY))).resolve()
        if not inherited.is_relative_to(root):
            raise RuntimeError("Mem0 was already imported with storage outside this workspace")
    _configure_before_import(state_dir)
    from mem0 import Memory
    from mem0.configs.base import MemoryConfig
    from mem0.embeddings.configs import EmbedderConfig
    from mem0.llms.configs import LlmConfig
    from mem0.memory import telemetry
    from mem0.utils import spacy_models
    from mem0.utils.factory import EmbedderFactory, LlmFactory
    from p0.memory.fixtures import DIMENSIONS, PROVIDER

    if telemetry.MEM0_TELEMETRY or telemetry.client_telemetry.posthog is not None:
        raise RuntimeError("Mem0 telemetry was enabled before the probe could disable it")
    # P0-only offline fixture guards. This version auto-downloads optional models
    # without config switches. Disable those lazy branches, even if installed.
    spacy_models._load_failed_full = True
    spacy_models._load_failed_lemma = True
    LlmFactory.register_provider(PROVIDER, "p0.memory.fixtures.OfflineLLM")
    EmbedderFactory.provider_to_class[PROVIDER] = "p0.memory.fixtures.OfflineEmbedding"
    # The public factory registry supports extensions, but 2.2.1's Pydantic
    # provider validators still use a fixed whitelist. Construct just these
    # two reviewed fixture config objects explicitly; do not impersonate OpenAI.
    llm = LlmConfig.model_construct(provider=PROVIDER, config={"model": "p0-additive-fixture"})
    embedder = EmbedderConfig.model_construct(
        provider=PROVIDER, config={"model": "p0-hash-v1", "embedding_dims": DIMENSIONS}
    )
    config = MemoryConfig(
        llm=llm,
        embedder=embedder,
        vector_store={
            "provider": "qdrant",
            "config": {
                "collection_name": "subergar_p0_memory",
                "embedding_model_dims": DIMENSIONS,
                "path": str(state_dir / "qdrant"),
                "on_disk": True,
            },
        },
        history_db_path=str(state_dir / "history.sqlite"),
        version="v1.1",
    )
    sdk = Memory(config)
    try:
        # Keep real Qdrant but prevent its optional fastembed model branch.
        sdk.vector_store._bm25_encoder = False
        # Mem0 shares its local Qdrant client with this second collection.
        sdk.entity_store._bm25_encoder = False
    except BaseException:
        sdk.close()
        sdk.vector_store.client.close()
        raise
    return sdk


def _nonempty(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string")
    return value.strip()


def _fact_key(text):
    matched = re.fullmatch(r"([\w.-]+)\s*=\s*(.+)", text, flags=re.UNICODE)
    return matched.group(1).casefold() if matched else None


class MemoryProbe:
    """Synchronous single-owner service; close before reopening the same path."""

    def __init__(self, state_dir, sdk):
        self.state_dir = state_dir
        self._sdk = sdk
        self._lock = threading.RLock()
        self._closed = False
        self._controls = sqlite3.connect(state_dir / "controls.sqlite", check_same_thread=False)
        self._controls.row_factory = sqlite3.Row
        self._controls.executescript("""
            CREATE TABLE IF NOT EXISTS memories (
                memory_id TEXT PRIMARY KEY,
                fact_key TEXT,
                pinned INTEGER NOT NULL DEFAULT 0,
                deleted INTEGER NOT NULL DEFAULT 0
            );
            CREATE UNIQUE INDEX IF NOT EXISTS active_fact_key
                ON memories(fact_key) WHERE deleted=0 AND fact_key IS NOT NULL;
            CREATE TABLE IF NOT EXISTS events (
                event_id TEXT PRIMARY KEY,
                memory_id TEXT NOT NULL,
                outcome TEXT NOT NULL,
                received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS deletion_suppressions (
                event_id TEXT PRIMARY KEY,
                memory_id TEXT NOT NULL,
                deleted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
        """)
        self._controls.commit()

    def _check_open(self):
        if self._closed:
            raise RuntimeError("Memory probe is closed")

    def _control(self, memory_id):
        return self._controls.execute(
            "SELECT * FROM memories WHERE memory_id=?", (memory_id,)
        ).fetchone()

    def _object(self, sdk_object):
        if sdk_object is None:
            return None
        control = self._control(sdk_object["id"])
        if control is not None and control["deleted"]:
            return None
        result = {
            "memory_id": sdk_object["id"],
            "text": sdk_object["memory"],
            "pinned": bool(control["pinned"]) if control is not None else False,
        }
        if "score" in sdk_object:
            result["score"] = sdk_object["score"]
        return result

    def _live_object(self, memory_id):
        memory_id = _nonempty(memory_id, "memory_id")
        result = self._object(self._sdk.get(memory_id))
        if result is None:
            raise ValueError(f"Memory {memory_id} does not exist")
        return result

    def _record_event(self, event_id, memory_id, outcome):
        self._controls.execute(
            "INSERT INTO events(event_id,memory_id,outcome) VALUES(?,?,?)",
            (event_id, memory_id, outcome),
        )
        self._controls.commit()

    def add(self, text, event_id):
        text = _nonempty(text, "text")
        event_id = _nonempty(event_id, "event_id")
        with self._lock, _offline_calls():
            self._check_open()
            receipt = self._controls.execute(
                "SELECT * FROM events WHERE event_id=?", (event_id,)
            ).fetchone()
            if receipt is not None:
                suppressed = receipt["outcome"] in {"pinned", "deleted"}
                result = self._object(self._sdk.get(receipt["memory_id"])) or {
                    "memory_id": receipt["memory_id"]
                }
                return {**result, "duplicate": True, "suppressed": suppressed}
            key = _fact_key(text)
            existing = self._controls.execute(
                "SELECT * FROM memories WHERE fact_key=? AND deleted=0", (key,)
            ).fetchone() if key is not None else None
            if key is None:
                # Mem0's native content-hash dedup can return no ADD for an
                # identical fact from a new event. Resolve it via real search,
                # then save the new receipt rather than inventing an ID.
                exact = next((
                    row for row in self._sdk.search(text, filters={"user_id": USER_ID})["results"]
                    if row["memory"] == text and self._object(row) is not None
                ), None)
                if exact is not None:
                    self._record_event(event_id, exact["id"], "applied")
                    return {**self._object(exact), "suppressed": False}
            if existing is not None:
                memory_id = existing["memory_id"]
                current = self._live_object(memory_id)
                if existing["pinned"] and current["text"] != text:
                    self._record_event(event_id, memory_id, "pinned")
                    return {**current, "suppressed": True}
                # 2.2.1's native add is ADD-only. Exact fixture-key routing is our
                # rule, while content/vector/history mutation is real Mem0.
                if current["text"] != text:
                    self._sdk.update(memory_id, text=text)
                self._record_event(event_id, memory_id, "applied")
                return {**self._live_object(memory_id), "suppressed": False}
            added = self._sdk.add(text, user_id=USER_ID, metadata={"event_id": event_id})
            results = added["results"]
            if len(results) != 1 or results[0]["event"] != "ADD":
                raise RuntimeError("P0 fixture expected exactly one real Mem0 ADD")
            memory_id = results[0]["id"]
            self._controls.execute(
                "INSERT INTO memories(memory_id,fact_key) VALUES(?,?)", (memory_id, key)
            )
            self._record_event(event_id, memory_id, "applied")
            return {**self._live_object(memory_id), "suppressed": False}

    def search(self, query):
        query = _nonempty(query, "query")
        with self._lock, _offline_calls():
            self._check_open()
            results = self._sdk.search(query, filters={"user_id": USER_ID})["results"]
            return [item for raw in results if (item := self._object(raw)) is not None]

    def get(self, memory_id):
        memory_id = _nonempty(memory_id, "memory_id")
        with self._lock, _offline_calls():
            self._check_open()
            return self._object(self._sdk.get(memory_id))

    def history(self, memory_id):
        memory_id = _nonempty(memory_id, "memory_id")
        with self._lock, _offline_calls():
            self._check_open()
            return self._sdk.history(memory_id)

    def update(self, memory_id, text):
        text = _nonempty(text, "text")
        with self._lock, _offline_calls():
            self._check_open()
            self._live_object(memory_id)
            key = _fact_key(text)
            collision = self._controls.execute(
                "SELECT memory_id FROM memories WHERE fact_key=? AND deleted=0 AND memory_id<>?",
                (key, memory_id),
            ).fetchone() if key is not None else None
            if collision is not None:
                raise ValueError("Manual update would collide with another active fixture fact key")
            # Explicit user updates bypass pin, but go through the SDK's public
            # re-embedding and history API, exactly like automatic wrapper edits.
            self._sdk.update(memory_id, text=text)
            if key is not None:
                self._controls.execute(
                    "UPDATE memories SET fact_key=? WHERE memory_id=?", (key, memory_id)
                )
                self._controls.commit()
            return self._live_object(memory_id)

    def _set_pin(self, memory_id, pinned):
        with self._lock, _offline_calls():
            self._check_open()
            self._live_object(memory_id)
            self._controls.execute(
                "UPDATE memories SET pinned=? WHERE memory_id=?", (int(pinned), memory_id)
            )
            self._controls.commit()
            return self._live_object(memory_id)

    def pin(self, memory_id):
        return self._set_pin(memory_id, True)

    def unpin(self, memory_id):
        return self._set_pin(memory_id, False)

    def forget(self, memory_id):
        with self._lock, _offline_calls():
            self._check_open()
            control = self._control(memory_id)
            if control is not None and control["deleted"]:
                # Retry a deletion that was interrupted after the suppression
                # commit; receipts stay suppressed throughout the retry.
                if self._sdk.get(memory_id) is not None:
                    self._sdk.delete(memory_id)
                return {"memory_id": memory_id, "deleted": True}
            self._live_object(memory_id)
            # Durable suppression precedes deletion. A crash can leave a hidden
            # vector (documented P0 limit), but cannot reapply a processed event.
            self._controls.execute(
                "INSERT OR IGNORE INTO deletion_suppressions(event_id,memory_id) "
                "SELECT event_id,memory_id FROM events WHERE memory_id=?", (memory_id,)
            )
            self._controls.execute(
                "UPDATE events SET outcome='deleted' WHERE memory_id=?", (memory_id,)
            )
            self._controls.execute(
                "UPDATE memories SET deleted=1,pinned=0 WHERE memory_id=?", (memory_id,)
            )
            self._controls.commit()
            self._sdk.delete(memory_id)
            return {"memory_id": memory_id, "deleted": True}

    def close(self):
        with self._lock, _offline_calls():
            if self._closed:
                return
            try:
                self._sdk.close()  # Mem0 2.2.1 closes SQLite, but not Qdrant.
            finally:
                try:
                    self._sdk.vector_store.client.close()
                finally:
                    self._controls.close()
                    self._closed = True


def build_memory(state_dir: Path) -> MemoryProbe:
    """Build only with explicit, validated storage; no default Mem0 paths used."""
    with _BUILD_LOCK, _offline_calls():
        state_dir = _validated_directory(state_dir)
        sdk = _create_sdk(state_dir)
        try:
            return MemoryProbe(state_dir, sdk)
        except BaseException:
            sdk.close()
            sdk.vector_store.client.close()
            raise

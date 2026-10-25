"""Focused real-library evidence. Run through the supervisor's p0/manage.py."""
from __future__ import annotations

import importlib.metadata
import json
import os
from pathlib import Path
import socket
import sqlite3
import sys
import uuid

from p0.memory.probe import USER_ID, _offline_calls, build_memory


def main():
    root = Path(os.environ["SUBERGAR_WORKSPACE_ROOT"]).resolve()
    base = Path(os.environ["SUBERGAR_P0_STATE_DIR"]) / f"smoke-{uuid.uuid4().hex}"
    base.mkdir(parents=True)
    writes = set()
    config_reads = set()
    network = []

    def audit(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname"}:
            network.append(event)
        candidate_paths = []
        if event == "open":
            path, mode, flags = args
            if isinstance(path, (str, bytes, os.PathLike)):
                if str(path).endswith("config.json"):
                    config_reads.add(str(Path(path).resolve()))
                if (isinstance(mode, str) and any(char in mode for char in "wax+")) or (
                    isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT)
                ):
                    candidate_paths.append(path)
        elif event in {"os.mkdir", "os.remove", "os.rmdir", "sqlite3.connect"}:
            candidate_paths.append(args[0])
        elif event in {"os.rename", "os.replace"}:
            candidate_paths.extend(args[:2])
        elif event == "os.symlink":
            candidate_paths.append(args[1])
        for candidate in candidate_paths:
            if isinstance(candidate, (str, bytes, os.PathLike)):
                path = Path(candidate).absolute()
                # Inspect the destination parent for symlink writes themselves.
                resolved = path.parent.resolve() / path.name if event in {
                    "os.symlink", "os.remove", "os.rmdir"
                } else path.resolve()
                if not resolved.is_relative_to(root):
                    raise AssertionError(f"Workspace boundary write attempted: {event} {resolved}")
                writes.add(str(resolved))

    sys.addaudithook(audit)
    outside = Path("/private/tmp") / f"subergar-p0-rejected-{uuid.uuid4().hex}"
    try:
        build_memory(outside)
        raise AssertionError("Outside state directory was accepted")
    except ValueError:
        pass
    assert not outside.exists()
    escaped = base / "escaped"
    escaped.symlink_to(outside, target_is_directory=True)
    try:
        build_memory(escaped)
        raise AssertionError("State-directory symlink escape was accepted")
    except ValueError:
        pass
    escaped.unlink()
    storage = base / "nested-escape"
    storage.mkdir()
    (storage / "qdrant").symlink_to(outside, target_is_directory=True)
    try:
        build_memory(storage)
        raise AssertionError("Nested storage symlink was accepted")
    except ValueError:
        pass
    (storage / "qdrant").unlink()
    assert "mem0" not in sys.modules, "Invalid state validation imported Mem0"

    native = build_memory(base / "native")
    try:
        with _offline_calls():
            first = native._sdk.add("editor=vim", user_id=USER_ID)["results"][0]
            second = native._sdk.add("editor=emacs", user_id=USER_ID)["results"][0]
        assert first["id"] != second["id"]
        native_evidence = {
            "ids_distinct": True,
            "events": [first["event"], second["event"]],
            "first_history": [row["event"] for row in native.history(first["id"])],
            "second_history": [row["event"] for row in native.history(second["id"])],
            "search_texts": sorted(row["text"] for row in native.search("editor")),
        }
        assert native_evidence["search_texts"] == ["editor=emacs", "editor=vim"]
    finally:
        native.close()

    state = base / "wrapped"
    memory = build_memory(state)
    try:
        first = memory.add("editor=vim", "event-1")
        memory_id = first["memory_id"]
        duplicate = memory.add("editor=vim", "event-1")
        assert duplicate["memory_id"] == memory_id and duplicate["duplicate"]
        assert len(memory.history(memory_id)) == 1
        second = memory.add("editor=emacs", "event-2")
        assert second["memory_id"] == memory_id and second["text"] == "editor=emacs"
        assert [row["event"] for row in memory.history(memory_id)] == ["ADD", "UPDATE"]
        assert memory.search("editor")[0]["text"] == "editor=emacs"
        assert memory.search("emacs")[0]["memory_id"] == memory_id
        assert memory.search("vim") == [], "Old embedding still matched the replaced value"
        memory.pin(memory_id)
        frozen = memory.add("editor=nano", "event-3")
        assert frozen["memory_id"] == memory_id and frozen["suppressed"]
        assert frozen["text"] == "editor=emacs"
        assert len(memory.history(memory_id)) == 2
        assert memory.add("editor=nano", "event-3")["suppressed"]
        edited = memory.update(memory_id, "editor=helix")
        assert edited["pinned"] and edited["text"] == "editor=helix"
        assert memory.search("helix")[0]["text"] == "editor=helix"
        memory.unpin(memory_id)
        assert memory.add("editor=zed", "event-4")["text"] == "editor=zed"
        memory.pin(memory_id)
        events_before_close = [row["event"] for row in memory.history(memory_id)]
        assert events_before_close == ["ADD", "UPDATE", "UPDATE", "UPDATE"]
    finally:
        memory.close()
        memory.close()

    memory = build_memory(state)
    try:
        assert memory.get(memory_id)["text"] == "editor=zed"
        assert memory.get(memory_id)["pinned"]
        assert memory.search("zed")[0]["memory_id"] == memory_id
        assert memory.add("editor=code", "event-5")["suppressed"]
        assert memory.forget(memory_id) == {"memory_id": memory_id, "deleted": True}
        assert memory.get(memory_id) is None
        assert memory.search("editor") == []
        assert memory.history(memory_id)[-1]["event"] == "DELETE"
        assert memory.history(memory_id)[-1]["is_deleted"]
        for index in range(1, 6):
            receipt = memory.add("editor=vim", f"event-{index}")
            assert receipt["memory_id"] == memory_id and receipt["suppressed"]
        assert memory.forget(memory_id)["deleted"]
    finally:
        memory.close()

    memory = build_memory(state)
    try:
        assert memory.get(memory_id) is None
        assert memory.search("editor") == []
        assert memory.add("editor=vim", "event-1")["suppressed"]
        final_history = memory.history(memory_id)
    finally:
        memory.close()
    with sqlite3.connect(state / "controls.sqlite") as controls:
        suppressions = controls.execute("SELECT COUNT(*) FROM deletion_suppressions").fetchone()[0]
        assert suppressions == 5
    assert (state / "history.sqlite").is_file()
    assert (state / "qdrant" / "collection" / "subergar_p0_memory" / "storage.sqlite").is_file()
    assert (base / "native" / "mem0" / "config.json").is_file()
    assert all(Path(path).is_relative_to(root) for path in config_reads)
    assert network == [], f"Library attempted network I/O: {network}"
    # Verify the guard itself, after collecting the zero-attempt library result.
    try:
        with _offline_calls(), socket.socket() as client:
            client.connect(("127.0.0.1", 9))
        raise AssertionError("Offline network guard failed")
    except RuntimeError as error:
        assert "Network access is disabled" in str(error)

    print(json.dumps({
        "evidence": "real Mem0/Qdrant execution with deterministic offline model fixtures",
        "versions": {name: importlib.metadata.version(name) for name in ("mem0ai", "qdrant-client")},
        "state_dir": str(base),
        "native_add_comparison": native_evidence,
        "wrapped_same_id": True,
        "history_events": [row["event"] for row in final_history],
        "deletion_suppression_rows": suppressions,
        "persistence_reopen": "passed twice after explicit close",
        "path_checks": ["outside", "state symlink escape", "nested storage symlink", "lazy import"],
        "library_network_attempts": 0,
        "network_guard_self_check": "passed",
        "audited_write_destinations": len(writes),
        "mem0_config_paths": sorted(config_reads),
    }, indent=2))


if __name__ == "__main__":
    main()

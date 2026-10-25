"""Black-box Mem0 behavior using the contract's deterministic fact fixture."""
from __future__ import annotations

import importlib
import inspect
import sqlite3

import pytest

from conftest import invoke


async def build(state_dir):
    service = importlib.import_module("p0.memory.probe").build_memory(state_dir)
    return await service if inspect.isawaitable(service) else service


def assert_record(record, memory_id, text, pinned=False):
    assert isinstance(record, dict)
    assert record["memory_id"] == memory_id
    assert record["text"] == text
    assert record["pinned"] is pinned


def history_texts(history):
    assert isinstance(history, list), "history must expose Mem0's history records"
    assert all(isinstance(row, dict) for row in history)
    return {
        value
        for row in history
        for key, value in row.items()
        if key in {"old_memory", "new_memory", "memory", "text"} and isinstance(value, str)
    }


@pytest.mark.asyncio
async def test_memory_add_event_dedup_update_search_and_history(memory):
    first = await invoke(memory, "add", "editor=vim", "event-editor-1")
    memory_id = first["memory_id"]
    assert isinstance(memory_id, str) and memory_id
    assert_record(await invoke(memory, "get", memory_id), memory_id, "editor=vim")
    before = await invoke(memory, "history", memory_id)
    repeated = await invoke(memory, "add", "editor=vim", "event-editor-1")
    assert repeated["memory_id"] == memory_id
    assert await invoke(memory, "history", memory_id) == before
    hits = await invoke(memory, "search", "editor")
    assert isinstance(hits, list)
    assert [row["memory_id"] for row in hits].count(memory_id) == 1
    assert_record(await invoke(memory, "update", memory_id, "editor=emacs"), memory_id, "editor=emacs")
    assert_record(await invoke(memory, "get", memory_id), memory_id, "editor=emacs")
    hits = await invoke(memory, "search", "editor")
    assert_record(next(row for row in hits if row["memory_id"] == memory_id), memory_id, "editor=emacs")
    assert all(row["text"] != "editor=vim" for row in hits)
    history = await invoke(memory, "history", memory_id)
    assert len(history) > len(before)
    assert {"editor=vim", "editor=emacs"} <= history_texts(history)


@pytest.mark.asyncio
async def test_real_automatic_update_pin_manual_update_and_unpin(memory):
    first = await invoke(memory, "add", "editor=vim", "auto-editor-1")
    memory_id = first["memory_id"]
    automatic = await invoke(memory, "add", "editor=emacs", "auto-editor-2")
    assert automatic["memory_id"] == memory_id
    assert_record(await invoke(memory, "get", memory_id), memory_id, "editor=emacs")
    assert {"editor=vim", "editor=emacs"} <= history_texts(await invoke(memory, "history", memory_id))
    assert_record(await invoke(memory, "pin", memory_id), memory_id, "editor=emacs", pinned=True)
    before = await invoke(memory, "history", memory_id)
    conflict = await invoke(memory, "add", "editor=nano", "auto-editor-3")
    assert conflict["memory_id"] == memory_id
    assert conflict["suppressed"] is True
    assert_record(await invoke(memory, "get", memory_id), memory_id, "editor=emacs", pinned=True)
    assert await invoke(memory, "history", memory_id) == before
    assert_record(await invoke(memory, "update", memory_id, "editor=helix"), memory_id, "editor=helix", pinned=True)
    assert_record(await invoke(memory, "unpin", memory_id), memory_id, "editor=helix")
    resumed = await invoke(memory, "add", "editor=kakoune", "auto-editor-4")
    assert resumed["memory_id"] == memory_id
    assert_record(await invoke(memory, "get", memory_id), memory_id, "editor=kakoune")


@pytest.mark.asyncio
async def test_memory_restart_persists_content_history_pin_and_event_dedup(tmp_path):
    state_dir = tmp_path / "restart-memory"
    service = await build(state_dir)
    try:
        memory_id = (await invoke(service, "add", "editor=vim", "persistent-event"))["memory_id"]
        await invoke(service, "update", memory_id, "editor=emacs")
        await invoke(service, "pin", memory_id)
        history = await invoke(service, "history", memory_id)
    finally:
        await invoke(service, "close")
    reopened = await build(state_dir)
    try:
        assert_record(await invoke(reopened, "get", memory_id), memory_id, "editor=emacs", pinned=True)
        assert await invoke(reopened, "history", memory_id) == history
        assert (await invoke(reopened, "add", "editor=vim", "persistent-event"))["memory_id"] == memory_id
        assert_record(await invoke(reopened, "get", memory_id), memory_id, "editor=emacs", pinned=True)
        hits = await invoke(reopened, "search", "editor")
        assert_record(next(row for row in hits if row["memory_id"] == memory_id), memory_id, "editor=emacs", pinned=True)
    finally:
        await invoke(reopened, "close")
    # Inspect persisted artifacts only: do not obtain implementation internals.
    files = [path for path in state_dir.rglob("*") if path.is_file()]
    assert any("collection" in path.parts or "collections" in path.parts for path in files), "Expected persistent Qdrant collection storage"
    histories = []
    for path in files:
        with path.open("rb") as stream:
            sqlite_file = stream.read(16) == b"SQLite format 3\x00"
        if not sqlite_file:
            continue
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as database:
            tables = [row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            for table in tables:
                quoted = '"' + table.replace('"', '""') + '"'
                columns = {row[1] for row in database.execute(f"PRAGMA table_info({quoted})")}
                if {"old_memory", "new_memory"} <= columns:
                    histories.extend(database.execute(f"SELECT old_memory, new_memory FROM {quoted}").fetchall())
    assert any("editor=emacs" in row for row in histories), "Expected Mem0 SQLite update history inside state_dir"


@pytest.mark.asyncio
async def test_forget_suppresses_processed_event_after_restart(tmp_path):
    state_dir = tmp_path / "deleted-memory"
    service = await build(state_dir)
    try:
        memory_id = (await invoke(service, "add", "editor=vim", "deleted-event"))["memory_id"]
        result = await invoke(service, "forget", memory_id)
        assert result["memory_id"] == memory_id and result["deleted"] is True
        assert await invoke(service, "get", memory_id) is None
        assert all(row["memory_id"] != memory_id for row in await invoke(service, "search", "editor"))
        repeat = await invoke(service, "add", "editor=vim", "deleted-event")
        assert repeat["memory_id"] == memory_id and repeat["suppressed"] is True
        assert await invoke(service, "get", memory_id) is None
    finally:
        await invoke(service, "close")
    reopened = await build(state_dir)
    try:
        repeat = await invoke(reopened, "add", "editor=vim", "deleted-event")
        assert repeat["memory_id"] == memory_id and repeat["suppressed"] is True
        assert await invoke(reopened, "get", memory_id) is None
        assert all(row["memory_id"] != memory_id for row in await invoke(reopened, "search", "editor"))
    finally:
        await invoke(reopened, "close")

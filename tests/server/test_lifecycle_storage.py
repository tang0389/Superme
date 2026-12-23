from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading
from uuid import UUID

import pytest

from .helpers import DEFAULT_SETTINGS, settings_file


def test_runtime_identity_lifecycle_and_same_process_lock(runtime_class, data_dir, hub_error):
    first, second = runtime_class(data_dir), runtime_class(data_dir)
    assert str(UUID(first.instance_id)) == first.instance_id
    assert first.instance_id != second.instance_id
    assert first.started is False
    try:
        first.start()
        assert first.started is True
        assert first.schema_version == 24
        assert first.settings.schema_version == 1
        before = (data_dir / "config/settings.yaml").read_bytes()
        with pytest.raises(hub_error) as caught:
            second.start()
        assert caught.value.code
        assert second.started is False
        assert (data_dir / "config/settings.yaml").read_bytes() == before
        first.close()
        first.close()
        assert first.started is False
        second.start()
        assert second.started is True
    finally:
        first.close()
        second.close()


def test_different_directories_have_independent_locks(runtime_class, sandbox):
    first = runtime_class(sandbox / "first")
    second = runtime_class(sandbox / "second")
    try:
        first.start()
        second.start()
        assert first.started and second.started
    finally:
        second.close()
        first.close()


def test_cross_process_lock_conflict_has_no_registry_or_config_write(runtime, data_dir, runtime_child):
    item = runtime.registry.create({"type": "tool", "name": "owner data"})
    config = (data_dir / "config/settings.yaml").read_bytes()
    contender = runtime_child(data_dir)
    result = contender.first_json()
    assert result["started"] is False
    assert isinstance(result["code"], str) and result["code"]
    contender.process.wait(timeout=5)
    assert contender.process.returncode != 0
    assert runtime.registry.list() == [item]
    assert (data_dir / "config/settings.yaml").read_bytes() == config


def test_process_termination_releases_os_lock_without_deleting_file(
    data_dir, runtime_child, runtime_class
):
    owner = runtime_child(data_dir, "hold")
    assert owner.first_json()["started"] is True
    lock = data_dir / "instance.lock"
    assert lock.exists()
    owner.process.terminate()
    owner.process.wait(timeout=8)
    assert lock.exists(), "The test must exercise a retained lock file"
    successor = runtime_class(data_dir)
    try:
        successor.start()
        assert successor.started is True
    finally:
        successor.close()


def test_normal_child_close_releases_lock(data_dir, runtime_child, runtime_class):
    owner = runtime_child(data_dir)
    assert owner.first_json()["started"] is True
    assert owner.process.wait(timeout=8) == 0
    successor = runtime_class(data_dir)
    try:
        successor.start()
        assert successor.started
    finally:
        successor.close()


def test_registry_compare_and_swap_is_atomic_without_http(runtime, hub_error):
    item = runtime.registry.create({"type": "api", "name": "CAS", "capabilities": ["decide"]})
    barrier = threading.Barrier(8)

    def update(index):
        barrier.wait(timeout=10)
        try:
            return "ok", runtime.registry.update(item["id"], 1, {"name": f"candidate {index}"})
        except hub_error as error:
            return error.code, None

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(update, range(8)))
    assert [code for code, _ in outcomes].count("ok") == 1
    assert [code for code, _ in outcomes].count("version_conflict") == 7
    saved = runtime.registry.get(item["id"])
    winner = next(value for code, value in outcomes if code == "ok")
    assert saved == winner
    assert saved["version"] == 2


def test_first_migration_and_restart_are_idempotent(runtime_class, data_dir):
    settings_file(data_dir)
    database = data_dir / "state/superme.sqlite"
    database.parent.mkdir()
    # Start with an actual unversioned database and unrelated existing data.
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE p1b_preserved (value TEXT NOT NULL)")
        connection.execute("INSERT INTO p1b_preserved VALUES ('migration marker')")
        assert connection.execute("PRAGMA user_version").fetchone() == (0,)
    for _ in range(3):
        hub = runtime_class(data_dir)
        try:
            hub.start()
            assert hub.schema_version == 24
        finally:
            hub.close()
        with sqlite3.connect(database) as connection:
            assert connection.execute("PRAGMA user_version").fetchone() == (24,)
            assert connection.execute("SELECT value FROM p1b_preserved").fetchall() == [
                ("migration marker",)
            ]
            assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_future_schema_is_rejected_unchanged_and_releases_lock(
    runtime_class, data_dir, hub_error
):
    settings_file(data_dir)
    database = data_dir / "state/superme.sqlite"
    database.parent.mkdir()
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE p1b_future (value TEXT)")
        connection.execute("INSERT INTO p1b_future VALUES ('future preserved')")
        connection.execute("PRAGMA user_version=99")
    before = database.read_bytes()
    failing = runtime_class(data_dir)
    try:
        with pytest.raises(hub_error) as caught:
            failing.start()
        assert caught.value.code
        assert failing.started is False
        assert database.read_bytes() == before
        # Repair only our version marker, then prove a different runtime can start.
        with sqlite3.connect(database) as connection:
            assert connection.execute("PRAGMA user_version").fetchone() == (99,)
            assert connection.execute("SELECT value FROM p1b_future").fetchone() == ("future preserved",)
            connection.execute("PRAGMA user_version=0")
        successor = runtime_class(data_dir)
        try:
            successor.start()
            assert successor.started
        finally:
            successor.close()
    finally:
        failing.close()


def test_corrupt_database_is_preserved_and_failed_start_releases_lock(
    runtime_class, data_dir, hub_error
):
    settings_file(data_dir)
    database = data_dir / "state/superme.sqlite"
    database.parent.mkdir()
    original = b"P1B_CORRUPT_DATABASE_SENTINEL\x00not a SQLite file\xff"
    database.write_bytes(original)
    failing = runtime_class(data_dir)
    try:
        with pytest.raises(hub_error) as caught:
            failing.start()
        assert caught.value.code
        assert "P1B_CORRUPT_DATABASE_SENTINEL" not in str(caught.value)
        assert database.read_bytes() == original
        # Replacement is a test-controlled recovery, after preservation was asserted.
        database.unlink()
        successor = runtime_class(data_dir)
        try:
            successor.start()
            assert successor.schema_version == 24
        finally:
            successor.close()
    finally:
        failing.close()


def test_exclusive_sqlite_contention_fails_with_bounded_wait_and_no_migration(
    data_dir, runtime_child, runtime_class
):
    settings_file(data_dir)
    database = data_dir / "state/superme.sqlite"
    database.parent.mkdir()
    connection = sqlite3.connect(database)
    try:
        connection.execute("CREATE TABLE p1b_before_migration (value TEXT)")
        connection.execute("INSERT INTO p1b_before_migration VALUES ('retained')")
        connection.commit()
        connection.execute("BEGIN EXCLUSIVE")
        contender = runtime_child(data_dir)
        result = contender.first_json(timeout=30)
        assert result["started"] is False
        assert result["code"]
        assert contender.process.wait(timeout=5) != 0
        connection.rollback()
        assert connection.execute("PRAGMA user_version").fetchone() == (0,)
        assert connection.execute("SELECT value FROM p1b_before_migration").fetchone() == ("retained",)
        successor = runtime_class(data_dir)
        try:
            successor.start()
            assert successor.schema_version == 24
        finally:
            successor.close()
    finally:
        connection.close()

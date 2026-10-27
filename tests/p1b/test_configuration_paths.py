from __future__ import annotations

import json
from pathlib import Path
import sqlite3

import pytest

from .helpers import DEFAULT_SETTINGS, settings_file


INVALID_SETTINGS = [
    "schema_version: 2\nhost: 127.0.0.1\nport: 8766\nlog_level: INFO\n",
    "schema_version: 1\nhost: 0.0.0.0\nport: 8766\nlog_level: INFO\n",
    "schema_version: 1\nhost: example.com\nport: 8766\nlog_level: INFO\n",
    "schema_version: 1\nhost: 127.0.0.1.evil\nport: 8766\nlog_level: INFO\n",
    *[DEFAULT_SETTINGS.replace("port: 8766", f"port: {value}")
      for value in ("0", "65536", "-1", "true", "12.5", "null")],
    DEFAULT_SETTINGS.replace("log_level: INFO", "log_level: VALUE_SENTINEL"),
    DEFAULT_SETTINGS + "token: CONFIG_SECRET_SENTINEL\n",
    DEFAULT_SETTINGS + "config:\n  nested:\n    secret: CONFIG_SECRET_SENTINEL\n",
    "[not: valid: yaml",
    "- this\n- is\n- a\n- list\n",
    "null\n",
]


def test_first_settings_are_validated_pydantic_object(runtime, data_dir):
    import yaml
    from pydantic import BaseModel

    assert isinstance(runtime.settings, BaseModel)
    assert yaml.safe_load((data_dir / "config/settings.yaml").read_text()) == {
        "schema_version": 1, "host": "127.0.0.1", "port": 8766, "log_level": "INFO"
    }


@pytest.mark.parametrize("content", INVALID_SETTINGS)
def test_invalid_settings_are_not_overwritten_and_failure_releases_lock(
    runtime_class, data_dir, hub_error, content
):
    path = settings_file(data_dir, content)
    original = path.read_bytes()
    failing = runtime_class(data_dir)
    try:
        with pytest.raises(hub_error) as caught:
            failing.start()
        assert isinstance(caught.value.code, str) and caught.value.code
        assert "CONFIG_SECRET_SENTINEL" not in str(caught.value)
        assert "VALUE_SENTINEL" not in str(caught.value)
        assert path.read_bytes() == original
        assert not failing.started
        path.write_text(DEFAULT_SETTINGS, encoding="utf-8")
        successor = runtime_class(data_dir)
        try:
            successor.start()
            assert successor.started
        finally:
            successor.close()
    finally:
        failing.close()


def test_unsafe_yaml_constructor_is_never_executed(runtime_class, data_dir, sandbox, hub_error):
    trap = sandbox / "yaml_constructor_must_not_create"
    content = f"!!python/object/apply:builtins.open [{json.dumps(str(trap))}, 'w']\n"
    settings_file(data_dir, content)
    hub = runtime_class(data_dir)
    try:
        with pytest.raises(hub_error):
            hub.start()
        assert not trap.exists()
        assert (data_dir / "config/settings.yaml").read_text() == content
    finally:
        hub.close()


def test_missing_workspace_boundary_is_rejected(runtime_class, data_dir, monkeypatch, hub_error):
    monkeypatch.delenv("SUBERGAR_WORKSPACE_ROOT")
    hub = None
    try:
        with pytest.raises(hub_error) as caught:
            hub = runtime_class(data_dir)
            hub.start()
        assert caught.value.code
        assert not data_dir.exists()
    finally:
        if hub is not None:
            hub.close()


@pytest.mark.parametrize("lexical_escape", [False, True])
def test_data_directory_escape_is_refused_before_writing(
    runtime_class, sandbox, hub_error, lexical_escape
):
    # Sibling of the narrowed boundary, still inside the actual Subergar project.
    outside = sandbox.parent / "OUTSIDE_BOUNDARY_SENTINEL"
    escaped = sandbox / "unused/../../OUTSIDE_BOUNDARY_SENTINEL" if lexical_escape else outside
    hub = None
    try:
        with pytest.raises(hub_error) as caught:
            hub = runtime_class(escaped)
            hub.start()
        assert caught.value.code
        assert "OUTSIDE_BOUNDARY_SENTINEL" not in str(caught.value)
        assert not outside.exists()
        assert not (sandbox / "unused").exists()
    finally:
        if hub is not None:
            hub.close()


MANAGED_FILES = [
    "config/settings.yaml", "state/subergar.sqlite", "state/subergar.sqlite-wal",
    "state/subergar.sqlite-shm", "logs/hub.jsonl", "logs/hub.jsonl.1",
    "logs/hub.jsonl.2", "logs/hub.jsonl.3", "instance.lock",
]


def valid_target(path: Path, managed: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    if managed == "config/settings.yaml":
        path.write_text(DEFAULT_SETTINGS, encoding="utf-8")
    elif managed == "state/subergar.sqlite":
        with sqlite3.connect(path) as connection:
            connection.execute("PRAGMA user_version=0")
    else:
        path.write_bytes(b"")


@pytest.mark.parametrize("managed", MANAGED_FILES)
@pytest.mark.parametrize("target_inside_boundary", [False, True])
def test_managed_file_symlinks_are_rejected_without_touching_target(
    runtime_class, data_dir, sandbox, hub_error, managed, target_inside_boundary
):
    target_root = sandbox / "targets" if target_inside_boundary else sandbox.parent / "targets"
    target = target_root / managed
    valid_target(target, managed)
    before = target.read_bytes()
    link = data_dir / managed
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)
    hub = None
    try:
        with pytest.raises(hub_error) as caught:
            hub = runtime_class(data_dir)
            hub.start()
        assert caught.value.code
        assert target.read_bytes() == before
        assert link.is_symlink()
    finally:
        if hub is not None:
            hub.close()


@pytest.mark.parametrize("managed", [".", "config", "state", "logs"])
def test_managed_directory_symlink_escape_does_not_write_to_project_sibling(
    runtime_class, data_dir, sandbox, hub_error, managed
):
    outside = sandbox.parent / "directory_escape_target"
    outside.mkdir()
    marker = outside / "preserved"
    marker.write_bytes(b"preserved")
    if managed == ".":
        data_dir.symlink_to(outside, target_is_directory=True)
    else:
        data_dir.mkdir()
        (data_dir / managed).symlink_to(outside, target_is_directory=True)
    hub = None
    try:
        with pytest.raises(hub_error):
            hub = runtime_class(data_dir)
            hub.start()
        assert list(outside.iterdir()) == [marker]
        assert marker.read_bytes() == b"preserved"
    finally:
        if hub is not None:
            hub.close()

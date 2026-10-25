"""Runner symlink containment regression; dispatch is mocked for every case."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace

import pytest


WORKSPACE = Path(os.environ["SUBERGAR_WORKSPACE_ROOT"]).resolve()
SCOPE = "runner-symlink-probe"


@pytest.fixture
def runner(tmp_path, monkeypatch):
    source = Path(os.environ.get("SUBERGAR_TEST_RUNNER_SOURCE", str(WORKSPACE / "p0" / "manage.py"))).resolve()
    assert source.is_relative_to(WORKSPACE), "Runner source fixture must remain inside the real project"
    spec = importlib.util.spec_from_file_location("p0_runner_under_test", source)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert tmp_path.resolve().is_relative_to(WORKSPACE)
    narrowed_root = tmp_path / "virtual-workspace"
    narrowed_root.mkdir()
    outside_narrowed_root = tmp_path / "outside-virtual-workspace"
    outside_narrowed_root.mkdir()
    (outside_narrowed_root / "sentinel.txt").write_text("fixture remains inside the real project\n")
    calls = []

    def mocked_run(command, **kwargs):
        calls.append(tuple(command))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(module, "ROOT", narrowed_root)
    monkeypatch.setattr(module, "subprocess", SimpleNamespace(run=mocked_run))
    monkeypatch.setattr(module, "shutil", SimpleNamespace(which=lambda command: None))
    monkeypatch.setattr(module.sys, "argv", [str(source), "--scope", SCOPE, "--cwd", str(narrowed_root), "run", "pytest", "--collect-only"])
    return module, narrowed_root, outside_narrowed_root, calls


@pytest.mark.parametrize("storage", ["basetemp", "cache_dir"])
@pytest.mark.parametrize("symlink_level", ["ancestor", "scope_leaf"])
def test_pytest_managed_storage_rejects_existing_symlink_escape(runner, storage, symlink_level):
    module, root, outside, calls = runner
    parent = root / (".local/p0/pytest" if storage == "basetemp" else ".cache/pytest")
    link = parent if symlink_level == "ancestor" else parent / SCOPE
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(outside, target_is_directory=True)
    before = {path.relative_to(outside) for path in outside.rglob("*")}
    rejected = False
    try:
        module.main()
    except ValueError:
        rejected = True
    assert rejected, f"Runner accepted {storage} {symlink_level} escape and dispatched {len(calls)} mocked subprocess call(s)"
    assert calls == [], "No subprocess may receive an unvalidated storage path"
    assert {path.relative_to(outside) for path in outside.rglob("*")} == before
    assert (outside / "sentinel.txt").read_text() == "fixture remains inside the real project\n"


def test_pytest_managed_storage_dispatches_contained_paths(runner):
    module, root, outside, calls = runner
    assert module.main() == 0
    assert len(calls) == 1
    command = calls[0]
    temp = Path(command[command.index("--basetemp") + 1])
    cache = Path(next(argument.removeprefix("cache_dir=") for argument in command if argument.startswith("cache_dir=")))
    assert temp == root / ".local/p0/pytest" / SCOPE
    assert cache == root / ".cache/pytest" / SCOPE
    for directory in (temp, cache):
        assert directory.resolve().is_relative_to(root)
    assert temp.is_dir()
    assert set(path.name for path in outside.iterdir()) == {"sentinel.txt"}

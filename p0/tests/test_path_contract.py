"""Reject configured-root escapes without attempting writes outside the project."""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap

import pytest

from conftest import REPOSITORY


@pytest.mark.parametrize("module,factory", [("p0.gateway.app", "create_app"), ("p0.memory.probe", "build_memory")])
def test_state_factories_reject_outside_and_symlink_paths(tmp_path, module, factory):
    root = tmp_path / "configured-workspace"
    root.mkdir()
    outside = tmp_path / "outside-configured-root"
    outside.mkdir()
    (root / "escape").symlink_to(outside, target_is_directory=True)
    env = os.environ.copy()
    env["SUBERGAR_WORKSPACE_ROOT"] = str(root)
    # A narrower configured root keeps even a defective candidate's attempted
    # writes inside the actual Subergar workspace. A fresh process ensures the
    # environment is set before implementation import.
    code = textwrap.dedent("""
        import importlib
        import inspect
        import asyncio
        import sys
        from pathlib import Path
        factory = getattr(importlib.import_module(sys.argv[1]), sys.argv[2])
        async def check():
            try:
                factory()
            except TypeError:
                pass
            else:
                raise AssertionError("state_dir must be explicitly supplied")
            for value in sys.argv[3:]:
                path = Path(value)
                try:
                    result = factory(path)
                    if inspect.isawaitable(result):
                        result = await result
                except (ValueError, PermissionError):
                    pass
                else:
                    close = getattr(result, "close", None)
                    if close:
                        closed = close()
                        if inspect.isawaitable(closed):
                            await closed
                    raise AssertionError(f"Factory accepted escape: {path}")
                assert not path.exists(), f"Rejected path was created: {path}"
        asyncio.run(check())
    """)
    candidates = [outside / "state", root / ".." / outside.name / "traversal", root / "escape" / "symlink-state"]
    result = subprocess.run([sys.executable, "-c", code, module, factory, *map(str, candidates)], cwd=REPOSITORY, env=env, text=True, capture_output=True, timeout=45)
    assert result.returncode == 0, result.stdout + result.stderr
    assert list(outside.iterdir()) == []

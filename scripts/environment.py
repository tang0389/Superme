"""Environment shared by the development scripts: every cache, tool and temporary path stays in this checkout."""
from __future__ import annotations

import os
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def environment(scope: str) -> dict[str, str]:
    if not re.fullmatch(r"[a-z0-9_-]+", scope):
        raise ValueError("scope must use lowercase letters, digits, _ or -")
    env = os.environ.copy()
    paths = {
        "SUPERME_WORKSPACE_ROOT": ROOT,
        "UV_CACHE_DIR": ROOT / ".cache/uv",
        "UV_PYTHON_CACHE_DIR": ROOT / ".cache/uv-python",
        "UV_PYTHON_INSTALL_DIR": ROOT / ".local/python",
        "UV_PYTHON_BIN_DIR": ROOT / ".local/bin",
        "UV_TOOL_DIR": ROOT / ".local/tools",
        "UV_TOOL_BIN_DIR": ROOT / ".local/bin",
        "UV_PROJECT_ENVIRONMENT": ROOT / ".local/venv",
        "XDG_CACHE_HOME": ROOT / ".cache/xdg",
        "XDG_DATA_HOME": ROOT / ".local/xdg-data",
        "XDG_CONFIG_HOME": ROOT / ".local/xdg-config",
        "TMPDIR": ROOT / ".local/tmp" / scope,
        "PYTHONPYCACHEPREFIX": ROOT / ".cache/pycache" / scope,
        "HF_HOME": ROOT / ".cache/huggingface",
    }
    for key, path in paths.items():
        env[key] = str(managed_directory(path))
    env["HF_HUB_DISABLE_TELEMETRY"] = "1"
    env["UV_NO_PROGRESS"] = "1"
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    # Development and tests never inherit real provider keys.
    for key in tuple(env):
        if key.endswith("_API_KEY") or key in {"HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"}:
            del env[key]
    return env


def inside_root(path: str) -> Path:
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(ROOT):
        raise ValueError("working directory must stay inside the Superme workspace")
    return resolved


def managed_directory(path: Path) -> Path:
    """Reject existing symlink escapes before creating runner-owned storage."""
    resolved = inside_root(str(path))
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved

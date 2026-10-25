"""Supervisor-owned P0 environment runner; all mutable paths stay in this repo."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def environment(scope: str) -> dict[str, str]:
    if not re.fullmatch(r"[a-z0-9_-]+", scope):
        raise ValueError("scope must use lowercase letters, digits, _ or -")
    env = os.environ.copy()
    paths = {
        "SUBERGAR_WORKSPACE_ROOT": ROOT,
        "SUBERGAR_P0_STATE_DIR": ROOT / ".local/p0/state" / scope,
        "UV_CACHE_DIR": ROOT / ".cache/uv",
        "UV_PYTHON_CACHE_DIR": ROOT / ".cache/uv-python",
        "UV_PYTHON_INSTALL_DIR": ROOT / ".local/python",
        "UV_PYTHON_BIN_DIR": ROOT / ".local/bin",
        "UV_TOOL_DIR": ROOT / ".local/tools",
        "UV_TOOL_BIN_DIR": ROOT / ".local/bin",
        "UV_PROJECT_ENVIRONMENT": ROOT / ".local/p0/venv",
        "XDG_CACHE_HOME": ROOT / ".cache/xdg",
        "XDG_DATA_HOME": ROOT / ".local/xdg-data",
        "XDG_CONFIG_HOME": ROOT / ".local/xdg-config",
        "TMPDIR": ROOT / ".local/tmp" / scope,
        "PYTHONPYCACHEPREFIX": ROOT / ".cache/pycache" / scope,
        "TIKTOKEN_CACHE_DIR": ROOT / ".cache/tiktoken",
        "HF_HOME": ROOT / ".cache/huggingface",
        "MEM0_DIR": ROOT / ".local/p0/mem0" / scope,
    }
    for key, path in paths.items():
        env[key] = str(managed_directory(path))
    env["MEM0_TELEMETRY"] = "false"
    env["ANONYMIZED_TELEMETRY"] = "false"
    env["HF_HUB_DISABLE_TELEMETRY"] = "1"
    env["UV_NO_PROGRESS"] = "1"
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    # Offline model fixtures must not accidentally inherit real provider keys.
    for key in tuple(env):
        if key.endswith("_API_KEY") or key in {"HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"}:
            del env[key]
    return env


def inside_root(path: str) -> Path:
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(ROOT):
        raise ValueError("working directory must stay inside the Subergar workspace")
    return resolved


def managed_directory(path: Path) -> Path:
    """Reject existing symlink escapes before creating runner-owned storage."""
    resolved = inside_root(str(path))
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scope", default="supervisor")
    parser.add_argument("--cwd", default=str(ROOT))
    parser.add_argument(
        "action", choices=["env", "python-list", "lock", "sync", "run", "cache-prune", "cache-clean"]
    )
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    env = environment(args.scope)
    cwd = inside_root(args.cwd)
    uv = shutil.which("uv")
    if args.action == "env":
        visible_names = {
            "SUBERGAR_WORKSPACE_ROOT", "SUBERGAR_P0_STATE_DIR",
            "UV_CACHE_DIR", "UV_PYTHON_CACHE_DIR", "UV_PYTHON_INSTALL_DIR",
            "UV_PYTHON_BIN_DIR", "UV_TOOL_DIR", "UV_TOOL_BIN_DIR",
            "UV_PROJECT_ENVIRONMENT", "XDG_CACHE_HOME", "XDG_DATA_HOME",
            "XDG_CONFIG_HOME", "TMPDIR", "PYTHONPYCACHEPREFIX", "MEM0_DIR",
        }
        visible = {key: env[key] for key in sorted(visible_names)}
        print(json.dumps(visible, indent=2))
        return 0
    if args.action == "run":
        command = args.command
        if command and command[0] == "--":
            command = command[1:]
        if not command:
            parser.error("run requires a command")
        python = ROOT / ".local/p0/venv/bin/python"
        if command[0] == "python":
            command = [str(python), *command[1:]]
        elif command[0] == "pytest":
            temp = managed_directory(ROOT / ".local/p0/pytest" / args.scope)
            cache = managed_directory(ROOT / ".cache/pytest" / args.scope)
            command = [
                str(python), "-m", "pytest", "-p", "pytest_asyncio.plugin",
                "--basetemp", str(temp),
                "-o", f"cache_dir={cache}",
                *command[1:],
            ]
    else:
        if uv is None:
            parser.error("uv is not installed")
        base = [uv, "--no-config"]
        if args.action == "python-list":
            command = [*base, "python", "list", "--only-installed"]
        elif args.action in {"lock", "sync"}:
            command = [*base, args.action, "--project", str(ROOT / "p0"), "--python", "3.12"]
            if args.action == "sync":
                command.append("--locked")
        else:
            command = [*base, "cache", "prune" if args.action == "cache-prune" else "clean"]
    return subprocess.run(command, cwd=cwd, env=env, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())

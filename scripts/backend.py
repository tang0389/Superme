"""Run backend development with one shared, workspace-contained uv environment."""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def inside(path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(ROOT):
        raise ValueError("backend paths must remain inside Subergar")
    return resolved


def directory(path: Path) -> Path:
    resolved = inside(path)
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def environment(scope: str, cwd: Path) -> dict[str, str]:
    if not re.fullmatch(r"[a-z0-9_-]+", scope):
        raise ValueError("invalid scope")
    cwd = inside(cwd)
    spec = importlib.util.spec_from_file_location("subergar_environment", ROOT / "p0/manage.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    env = module.environment("backend-" + scope)
    env.update({
        "SUBERGAR_DATA_DIR": str(directory(ROOT / ".local/backend/state" / scope)),
        "PYTHONPATH": str(inside(cwd / "src")),
        "PYTHONSAFEPATH": "1",
        "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring",
        "UV_PYTHON_DOWNLOADS": "never",
        "UV_OFFLINE": "true",
    })
    return env


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", default="supervisor")
    parser.add_argument("--cwd", type=Path, default=ROOT)
    parser.add_argument("action", choices=["env", "lock", "sync", "run", "test"])
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    cwd = inside(args.cwd)
    env = environment(args.scope, cwd)
    python = ROOT / ".local/p0/venv/bin/python"
    # Validate the symlink target but execute the venv path: resolving the path
    # for execution would select the base interpreter and lose its site-packages.
    inside(python)
    if not python.is_file():
        parser.error("the supervisor-managed Python environment is missing")
    if args.action == "env":
        text = {key: env[key] for key in (
            "SUBERGAR_WORKSPACE_ROOT", "SUBERGAR_DATA_DIR", "PYTHONPATH",
            "UV_CACHE_DIR", "UV_PROJECT_ENVIRONMENT", "TMPDIR",
            "PYTHON_KEYRING_BACKEND",
        )}
        print(json.dumps(text, indent=2))
        return 0
    if args.action in {"lock", "sync"}:
        if cwd != ROOT:
            parser.error("only the supervisor root may manage dependencies")
        inside(ROOT / "pyproject.toml")
        inside(ROOT / "uv.lock")
        uv = shutil.which("uv")
        if not uv:
            parser.error("uv is required")
        command = [uv, "--no-config", args.action, "--project", str(ROOT), "--python", str(python)]
        if args.action == "sync":
            # Preserve P0's additional packages in the already shared environment.
            command.extend(["--locked", "--inexact"])
    elif args.action == "test":
        temp = directory(ROOT / ".local/backend/pytest" / args.scope)
        cache = directory(ROOT / ".cache/pytest" / ("backend-" + args.scope))
        command = [
            str(python), "-m", "pytest", "-p", "pytest_asyncio.plugin",
            "--basetemp", str(temp), "-o", f"cache_dir={cache}",
            *args.arguments,
        ]
    else:
        command = list(args.arguments)
        if command and command[0] == "--":
            command = command[1:]
        if not command:
            parser.error("run requires a command")
        if command[0] == "python":
            command[0] = str(python)
    return subprocess.run(command, cwd=cwd, env=env, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())

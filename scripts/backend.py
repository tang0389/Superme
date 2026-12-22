"""Run backend development with one shared, workspace-contained uv environment."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import signal
import shutil
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]


def inside(path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(ROOT):
        raise ValueError("backend paths must remain inside Superme")
    return resolved


def directory(path: Path) -> Path:
    resolved = inside(path)
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def checkout(path: Path) -> Path:
    """Accept only this root or an actual project-local registered worktree."""
    cwd = inside(path)
    if cwd == ROOT:
        return cwd
    pointer = cwd / ".git"
    try:
        if pointer.is_symlink() or not pointer.is_file():
            raise ValueError("cwd must be the project root or a registered worktree")
        text = pointer.read_text(encoding="utf-8").strip()
        if not text.startswith("gitdir: "):
            raise ValueError("invalid worktree registration")
        admin = Path(text[len("gitdir: "):])
        if not admin.is_absolute():
            admin = cwd / admin
        admin = inside(admin)
        if admin.parent != inside(ROOT / ".git/worktrees"):
            raise ValueError("worktree belongs to a different project")
        backlink = Path((admin / "gitdir").read_text(encoding="utf-8").strip())
        if not backlink.is_absolute():
            backlink = admin / backlink
        if inside(backlink) != pointer.resolve():
            raise ValueError("worktree registration does not match cwd")
    except (OSError, UnicodeError):
        raise ValueError("cwd must be the project root or a registered worktree") from None
    return cwd


def environment(scope: str, cwd: Path) -> dict[str, str]:
    if not re.fullmatch(r"[a-z0-9_-]+", scope):
        raise ValueError("invalid scope")
    cwd = checkout(cwd)
    spec = importlib.util.spec_from_file_location("superme_environment", ROOT / "scripts/environment.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    env = module.environment("backend-" + scope)
    env.update({
        "SUPERME_DATA_DIR": str(directory(ROOT / ".local/backend/state" / scope)),
        "PYTHONPATH": str(inside(cwd / "src")),
        "PYTHONSAFEPATH": "1",
        # Development never touches the macOS Keychain. The null backend discards writes
        # (credential saves fail loudly); SUPERME_KEYRING_BACKEND selects the project's
        # in-memory backend for previews: superme.core.credentials.MemoryKeyring
        "PYTHON_KEYRING_BACKEND": os.environ.get("SUPERME_KEYRING_BACKEND", "keyring.backends.null.Keyring"),
        # The backend serves the built Web UI from here; the window and the browser share it.
        "SUPERME_UI_DIR": os.environ.get("SUPERME_UI_DIR", str(ROOT / "frontend/dist")),
        "UV_PYTHON_DOWNLOADS": "never",
        "UV_OFFLINE": "true",
    })
    return env


def managed_run(command: list[str], cwd: Path, env: dict[str, str]) -> int:
    """Forward termination to the owned session and reap it before returning."""
    process: subprocess.Popen | None = None
    previous = {}
    received: int | None = None
    deadline: float | None = None

    def send_owned(signum: int) -> None:
        if process is not None:
            try:
                os.killpg(process.pid, signum)
            except ProcessLookupError:
                pass

    def group_alive() -> bool:
        if process is None:
            return False
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            return False
        return True

    def request_stop(signum, _frame) -> None:
        nonlocal received, deadline
        if received is None:
            received = signum
            deadline = time.monotonic() + 10.0
        send_owned(signum)

    try:
        for signum in (signal.SIGINT, signal.SIGTERM):
            previous[signum] = signal.signal(signum, request_stop)
        # Separate the job from the runner's foreground group. Otherwise Ctrl+C
        # could be delivered once by the terminal and again by this relay.
        process = subprocess.Popen(command, cwd=cwd, env=env, start_new_session=True)
        if received is not None:
            send_owned(received)
        while True:
            try:
                code = process.wait(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                if deadline is not None and time.monotonic() >= deadline:
                    send_owned(signal.SIGKILL)
                    code = process.wait(timeout=5)
                    break
    finally:
        try:
            if process is not None:
                # Also collect controlled descendants if their direct parent
                # exits before them. Only this newly created session is owned.
                if group_alive():
                    if received is None:
                        send_owned(signal.SIGTERM)
                    cleanup_deadline = deadline if deadline is not None else time.monotonic() + 10.0
                    while group_alive() and time.monotonic() < cleanup_deadline:
                        process.poll()
                        time.sleep(0.05)
                    if group_alive():
                        send_owned(signal.SIGKILL)
                if process.poll() is None:
                    process.wait(timeout=5)
        finally:
            for signum, handler in previous.items():
                signal.signal(signum, handler)
    return code if code >= 0 else 128 - code


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", default="dev")
    parser.add_argument("--cwd", type=Path, default=ROOT)
    parser.add_argument("action", choices=["env", "lock", "sync", "run", "test"])
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    cwd = checkout(args.cwd)
    env = environment(args.scope, cwd)
    python = ROOT / ".local/venv/bin/python"
    # Validate the symlink target but execute the venv path: resolving the path
    # for execution would select the base interpreter and lose its site-packages.
    inside(python)
    if not python.is_file() and args.action in {"run", "test"}:
        parser.error("the Python environment is missing; run: python3 scripts/backend.py sync")
    if args.action == "env":
        text = {key: env[key] for key in (
            "SUPERME_WORKSPACE_ROOT", "SUPERME_DATA_DIR", "PYTHONPATH",
            "UV_CACHE_DIR", "UV_PROJECT_ENVIRONMENT", "TMPDIR",
            "PYTHON_KEYRING_BACKEND",
        )}
        print(json.dumps(text, indent=2))
        return 0
    if args.action in {"lock", "sync"}:
        if cwd != ROOT:
            parser.error("only the main checkout may manage dependencies")
        inside(ROOT / "pyproject.toml")
        inside(ROOT / "uv.lock")
        uv = shutil.which("uv")
        if not uv:
            parser.error("uv is required")
        command = [uv, "--no-config", args.action, "--project", str(ROOT), "--python", "3.12", "--managed-python"]
        if args.action == "sync":
            command.append("--locked")
        for name in ("UV_OFFLINE", "UV_PYTHON_DOWNLOADS"):  # the only actions that may download
            del env[name]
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
    return managed_run(command, cwd, env)


if __name__ == "__main__":
    raise SystemExit(main())

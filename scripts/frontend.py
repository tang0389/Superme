"""Run the frontend with workspace-local dependencies, caches, and temp files."""
from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def inside(path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(ROOT):
        raise ValueError("frontend paths must remain inside Subergar")
    return resolved


def directory(path: Path) -> Path:
    resolved = inside(path)
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def environment(scope: str) -> dict[str, str]:
    if not re.fullmatch(r"[a-z0-9_-]+", scope):
        raise ValueError("invalid scope")
    spec = importlib.util.spec_from_file_location("subergar_environment", ROOT / "p0/manage.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    env = module.environment("frontend-" + scope)
    for key in tuple(env):
        if key.lower().startswith("npm_config_") or key in {
            "NPM_TOKEN", "NODE_AUTH_TOKEN", "NODE_OPTIONS", "NODE_PATH",
        }:
            del env[key]
    config = directory(ROOT / ".local/frontend/npm-config")
    for name in ("user.npmrc", "global.npmrc"):
        file = inside(config / name)
        if not file.exists():
            file.write_text("", encoding="utf-8")
    env.update({
        "NPM_CONFIG_USERCONFIG": str(config / "user.npmrc"),
        "NPM_CONFIG_GLOBALCONFIG": str(config / "global.npmrc"),
        "NPM_CONFIG_CACHE": str(directory(ROOT / ".cache/npm")),
        "NPM_CONFIG_PREFIX": str(directory(ROOT / ".local/frontend/npm-prefix")),
        "NPM_CONFIG_REGISTRY": "https://registry.npmjs.org",
        "NPM_CONFIG_UPDATE_NOTIFIER": "false",
        "NPM_CONFIG_AUDIT": "false",
        "NPM_CONFIG_FUND": "false",
        "NPM_CONFIG_IGNORE_SCRIPTS": "true",
        "NPM_CONFIG_FETCH_RETRIES": "0",
        "NPM_CONFIG_FETCH_TIMEOUT": "15000",
        "NODE_COMPILE_CACHE": str(directory(ROOT / ".cache/node" / scope)),
        "SUBERGAR_FRONTEND_CACHE_DIR": str(directory(ROOT / ".cache/frontend" / scope)),
    })
    return env


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", default="supervisor")
    parser.add_argument("--cwd", type=Path, default=ROOT / "frontend")
    parser.add_argument("action", choices=["install", "lock", "link", "dev", "build", "typecheck", "test", "cache-clean"])
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    cwd = inside(args.cwd)
    if not inside(cwd / "package.json").is_file():
        parser.error("cwd must be the workspace frontend directory")
    env = environment(args.scope)
    shared_modules = inside(ROOT / "frontend/node_modules")
    if args.action == "link":
        if cwd == ROOT / "frontend":
            return 0
        target = cwd / "node_modules"
        if target.is_symlink() and target.resolve() == shared_modules:
            return 0
        if target.exists() or target.is_symlink():
            parser.error("refusing to replace an existing node_modules path")
        target.symlink_to(shared_modules, target_is_directory=True)
        return 0
    npm = shutil.which("npm")
    if not npm:
        parser.error("npm is required")
    if args.action in {"install", "lock"}:
        if cwd != ROOT / "frontend":
            parser.error("only the supervisor frontend may install dependencies")
        inside(cwd / "node_modules")
        inside(cwd / "package-lock.json")
        if args.action == "lock":
            command = [npm, "install", "--package-lock-only", "--offline", "--ignore-scripts", "--no-audit", "--no-fund"]
        else:
            command = [npm, "ci" if (cwd / "package-lock.json").exists() else "install", "--ignore-scripts", "--no-audit", "--no-fund"]
    elif args.action == "cache-clean":
        command = [npm, "cache", "clean", "--force"]
    else:
        if args.action == "build":
            output = cwd / "dist"
            inside(output)
            if output.is_symlink() or (output.is_dir() and any(item.is_symlink() for item in output.rglob("*"))):
                parser.error("build output must not contain symbolic links")
        command = [npm, "run", args.action]
        if args.arguments:
            command.extend(["--", *args.arguments])
    return subprocess.run(command, cwd=cwd, env=env, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())

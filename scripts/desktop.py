"""Check, test, build and run the macOS window with workspace-contained Rust and Tauri tooling."""
from __future__ import annotations

import argparse
import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "desktop/macos"
MANIFEST = APP_DIR / "src-tauri/Cargo.toml"
TAURI_CLI = ROOT / "frontend/node_modules/@tauri-apps/cli/tauri.js"
TARGET = ROOT / ".cache/cargo-target"
BUNDLE_BINARY = TARGET / "release/bundle/macos/Subergar.app/Contents/MacOS/subergar-desktop"
ACTIONS = ["check", "test", "cargo", "build", "dev", "run"]


def directory(path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(ROOT):
        raise ValueError("desktop paths must remain inside Subergar")
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def environment(scope: str) -> dict[str, str]:
    if not re.fullmatch(r"[a-z0-9_-]+", scope):
        raise ValueError("invalid scope")
    spec = importlib.util.spec_from_file_location("subergar_environment", ROOT / "p0/manage.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    env = module.environment("desktop-" + scope)
    uv = shutil.which("uv")
    if not uv:
        raise SystemExit("uv is required on PATH to build the window (it starts the backend)")
    env.update({
        "CARGO_HOME": str(directory(ROOT / ".local/rust/cargo")),
        "CARGO_TARGET_DIR": str(directory(TARGET)),
        # Baked into the binary by build.rs: a Finder-launched app has no useful PATH.
        "SUBERGAR_DESKTOP_PYTHON3": shutil.which("python3") or sys.executable,
        "SUBERGAR_DESKTOP_UV": uv,
        "NPM_CONFIG_UPDATE_NOTIFIER": "false",
    })
    return env


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", default="supervisor")
    parser.add_argument("action", choices=ACTIONS)
    # Everything after the action is passed through verbatim (argparse would eat a leading "--"):
    # `test --offline` reaches cargo, `test -- --ignored` reaches the test binary.
    argv = sys.argv[1:]
    cut = next((index for index, item in enumerate(argv) if item in ACTIONS), len(argv)) + 1
    args = parser.parse_args(argv[:cut])
    extra = argv[cut:]
    env = environment(args.scope)
    cargo = shutil.which("cargo")
    if not cargo:
        parser.error("cargo is required (Homebrew rust)")
    if args.action in {"check", "test"}:
        command, cwd = [cargo, args.action, "--manifest-path", str(MANIFEST), *extra], ROOT
    elif args.action == "cargo":
        command, cwd = [cargo, *extra], MANIFEST.parent
    elif args.action == "run":
        if not BUNDLE_BINARY.is_file():
            parser.error("build the window first: python3 scripts/desktop.py build")
        command, cwd = [str(BUNDLE_BINARY), *extra], ROOT
    else:
        node = shutil.which("node")
        if not node or not TAURI_CLI.is_file():
            parser.error("node and the installed @tauri-apps/cli are required")
        command = [node, str(TAURI_CLI), args.action]
        if args.action == "build":
            command += ["--ci", "--bundles", "app"]
        command, cwd = command + extra, APP_DIR
    return subprocess.run(command, cwd=cwd, env=env, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())

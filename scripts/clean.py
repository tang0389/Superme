"""Remove regenerable workspace caches. Lists by default; deletes only with --yes.

Only the fixed allowlist below is ever touched. User data (.local/backend/state), the Python
environment (.local/p0/venv) and the toolchains (.local/rust, .local/python) are never on it.
"""
from __future__ import annotations

import argparse
import glob
import os
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
APP = ".cache/cargo-target/release"
CACHES = [
    (".cache/cargo-target/debug", "Rust check/test build; rebuilt by the next check"),
    (APP, "Rust release build, contains Superme.app; rebuilt by the next desktop build"),
    (".cache/pycache", "Python bytecode; rebuilt on import"),
    (".cache/pytest", "pytest cache"),
    (".cache/frontend", "Vite/Vitest caches"),
    (".cache/node", "Node compile cache"),
    (".cache/npm", "npm download cache; packages download again on the next install"),
    (".cache/uv", "uv download cache; packages download again on the next sync"),
    (".local/backend/pytest", "pytest temporary directories"),
    (".local/p0/pytest", "pytest temporary directories"),
    (".local/tmp", "scratch files"),
    ("tests/*/.artifacts", "test run artifacts"),
    (".local/backend/*.log", "old acceptance logs"),
    (".local/p0/*.log", "old acceptance logs"),
]


def size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    total = 0
    for directory, _, names in os.walk(path):
        for name in names:
            try:
                total += os.lstat(os.path.join(directory, name)).st_size
            except OSError:
                pass
    return total


def human(count: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if count < 1024 or unit == "GB":
            return f"{count:.0f} {unit}" if unit == "B" else f"{count:.1f} {unit}"
        count /= 1024
    return ""


def targets(keep_app: bool) -> list[tuple[Path, str]]:
    found = []
    for pattern, note in CACHES:
        if keep_app and pattern == APP:
            continue
        for match in sorted(glob.glob(str(ROOT / pattern))):
            path = Path(match)
            # Never follow a link out of the workspace; never touch anything outside it.
            if path.is_symlink() or not path.resolve().is_relative_to(ROOT) or not path.exists():
                continue
            found.append((path, note))
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--yes", action="store_true", help="delete; without it only list")
    parser.add_argument("--keep-app", action="store_true", help=f"keep {APP} (Superme.app)")
    args = parser.parse_args()
    total = 0
    for path, note in targets(args.keep_app):
        amount = size(path)
        total += amount
        print(f"{human(amount):>9}  {path.relative_to(ROOT)}  ({note})")
        if args.yes:
            shutil.rmtree(path) if path.is_dir() else path.unlink()
    print(f"{human(total):>9}  {'removed' if args.yes else 'can be removed; run again with --yes'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

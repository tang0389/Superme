"""Build the standalone Superme.app from this checkout; `dmg` then packs it for another Mac."""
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
OUT = ROOT / ".local/package"
STAGING = OUT / ".staging"
TARGET = ROOT / ".cache/cargo-target-package"
VERSION = re.search(r'__version__ = "([^"]+)"', (ROOT / "src/superme/__init__.py").read_text())[1]
NAME = f"Superme-{VERSION}-macos-arm64"
FOLDER = OUT / NAME  # the dmg's contents: Superme.app and a link to /Applications
INSTALLED = "/Applications/Superme.app/Contents/Resources/python"
# Removed from the interpreter tree: GUI toolkits, IDLE, pip, headers, extra launchers.
DROP = ["include", "share", "lib/pkgconfig", "lib/itcl*", "lib/tcl*", "lib/tk*", "lib/thread*", "lib/libtcl*",
        "lib/python3.12/idlelib", "lib/python3.12/tkinter", "lib/python3.12/turtledemo",
        "lib/python3.12/ensurepip", "lib/python3.12/lib-dynload/_tkinter*", "lib/python3.12/site-packages/*"]
KEEP_BIN = {"python3.12", "python3"}
MACHO = {b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"}
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"superme_{name}", ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(command: list, **kwargs) -> None:
    result = subprocess.run([str(part) for part in command], check=False, **kwargs)
    if result.returncode:
        raise SystemExit(f"failed ({result.returncode}): {' '.join(str(part) for part in command[:4])} …")


def base_python() -> Path:
    """The uv-managed CPython the development environment was made from (python-build-standalone)."""
    config = (ROOT / ".local/venv/pyvenv.cfg").read_text()
    home = Path(re.search(r"^home = (.+)$", config, re.M)[1].strip())
    return home.parent.resolve()


def build_window(env: dict[str, str], desktop) -> Path:
    cargo_home = env["CARGO_HOME"]
    env = dict(env, CARGO_TARGET_DIR=str(TARGET), SUPERME_PACKAGED="1",
               # No build-machine path in panic locations; the later remap (CARGO_HOME) wins.
               CARGO_ENCODED_RUSTFLAGS="\x1f".join([f"--remap-path-prefix={ROOT}=/superme",
                                                    f"--remap-path-prefix={cargo_home}=/cargo"]))
    node = shutil.which("node")
    if not node:
        raise SystemExit("node is required to run the Tauri CLI")
    run([node, desktop.TAURI_CLI, "build", "--ci", "--bundles", "app"], cwd=desktop.APP_DIR, env=env)
    return TARGET / "release/bundle/macos/Superme.app"


def install_dependencies(env: dict[str, str], site: Path, work: Path) -> None:
    """Exactly the locked runtime wheels for macOS 12+ on arm64, each file checked against uv.lock."""
    uv = shutil.which("uv")
    if not uv:
        raise SystemExit("uv is required")
    requirements = work / "requirements.txt"
    run([uv, "export", "--frozen", "--no-dev", "--no-emit-project", "--no-header", "--no-annotate",
         "--quiet", "--output-file", requirements], cwd=ROOT, env=env)
    command = [uv, "pip", "install", "--quiet", "--target", site, "--python", base_python() / "bin/python3.12",
               "--python-platform", "aarch64-apple-darwin", "--require-hashes", "--no-deps", "--no-build",
               "-r", requirements]
    env = dict(env, MACOSX_DEPLOYMENT_TARGET="12.0", UV_PYTHON_DOWNLOADS="never")
    if subprocess.run([*map(str, command), "--offline"], cwd=ROOT, env=env, check=False,
                      stderr=subprocess.DEVNULL).returncode:
        print("Some wheels are not in the workspace cache; downloading them from PyPI.", file=sys.stderr)
        run(command, cwd=ROOT, env=env)
    shutil.rmtree(site / "bin", ignore_errors=True)  # console scripts name the build path in their shebang


def assemble(app: Path, env: dict[str, str]) -> None:
    python = app / "Contents/Resources/python"
    shutil.copytree(base_python(), python, symlinks=True, ignore=SKIP)
    for pattern in DROP:
        for path in python.glob(pattern):
            shutil.rmtree(path) if path.is_dir() and not path.is_symlink() else path.unlink()
    for path in (python / "bin").iterdir():
        if path.name not in KEEP_BIN:
            path.unlink()
    # uv rewrote the build prefix to where it installed the interpreter; record the installed location instead.
    for data in (python / "lib/python3.12").glob("_sysconfigdata_*.py"):
        text = data.read_text()
        data.write_text(text.replace(re.search(r'"prefix": "([^"]+)"', text)[1], INSTALLED))
    # It also gave libpython an absolute install name; the interpreter itself loads it through @rpath.
    run(["install_name_tool", "-id", "@rpath/libpython3.12.dylib", python / "lib/libpython3.12.dylib"],
        stderr=subprocess.DEVNULL)
    site = python / "lib/python3.12/site-packages"
    install_dependencies(env, site, STAGING)
    shutil.copytree(ROOT / "src/superme", site / "superme", ignore=SKIP)
    shutil.copytree(ROOT / "frontend/dist", app / "Contents/Resources/ui")
    load("notices").write(python, app / "Contents/Resources/THIRD_PARTY_NOTICES.txt", env)
    for name in ("LICENSE", "NOTICE"):
        if (ROOT / name).is_file():
            shutil.copyfile(ROOT / name, app / "Contents/Resources" / name)
    # Bytecode that never goes stale and names the installed location, so a run never writes into the app.
    run([python / "bin/python3.12", "-I", "-B", "-m", "compileall", "-q", "-f", "-x", r"lib2to3/tests",
         "--invalidation-mode", "unchecked-hash", "-s", python, "-p", INSTALLED, python / "lib"])


def files(app: Path) -> list[Path]:
    return sorted(path for path in app.rglob("*") if path.is_file() and not path.is_symlink())


def check_paths(app: Path) -> None:
    """No build-machine path (the workspace lies in the home folder) in any file of the app."""
    needle = str(Path.home()).encode()
    found = [path for path in files(app) if needle in path.read_bytes()]
    if found:
        raise SystemExit("build-machine path found in:\n" + "\n".join(str(path.relative_to(app)) for path in found[:20]))


def sign(app: Path) -> None:
    inner = []
    for path in files(app / "Contents/Resources"):
        with path.open("rb") as handle:
            if handle.read(4) in MACHO:
                inner.append(path)
    for start in range(0, len(inner), 200):
        run(["codesign", "--force", "--sign", "-", *inner[start:start + 200]], stderr=subprocess.DEVNULL)
    run(["codesign", "--force", "--sign", "-", app], stderr=subprocess.DEVNULL)
    verify(app)


def verify(app: Path) -> None:
    run(["codesign", "--verify", "--deep", "--strict", app])


def smoke(app: Path) -> None:
    """Import the backend and its heaviest dependencies the way the window runs them; nothing may be written."""
    before = files(app)
    run([app / "Contents/Resources/python/bin/python3.12", "-I", "-B", "-c", "import superme.app, qdrant_client"],
        cwd=STAGING)
    if files(app) != before:
        raise SystemExit("running the bundled Python wrote into the app")
    verify(app)


def build_app() -> None:
    desktop = load("desktop")
    env = desktop.environment("package")
    run([sys.executable, ROOT / "scripts/frontend.py", "--scope", "package", "build"])
    built = build_window(env, desktop)
    shutil.rmtree(STAGING, ignore_errors=True)
    STAGING.mkdir(parents=True)
    app = STAGING / NAME / "Superme.app"
    shutil.copytree(built, app, symlinks=True)
    assemble(app, env)
    check_paths(app)
    sign(app)
    smoke(app)
    (app.parent / "Applications").symlink_to("/Applications")
    shutil.rmtree(FOLDER, ignore_errors=True)
    (OUT / f"{NAME}.dmg").unlink(missing_ok=True)
    (STAGING / NAME).rename(FOLDER)
    shutil.rmtree(STAGING)
    print(f"{FOLDER / 'Superme.app'}\nNext, in your own terminal: python3 {ROOT / 'scripts/package.py'} dmg")


def build_dmg() -> None:
    app = FOLDER / "Superme.app"
    if not app.is_dir():
        raise SystemExit(f"build the app first: python3 {ROOT / 'scripts/package.py'}")
    verify(app)
    partial = OUT / f"{NAME}.partial.dmg"
    partial.unlink(missing_ok=True)
    run(["hdiutil", "create", "-quiet", "-volname", "Superme", "-srcfolder", FOLDER, "-fs", "HFS+",
         "-format", "ULMO", "-ov", partial])
    partial.rename(OUT / f"{NAME}.dmg")
    print(OUT / f"{NAME}.dmg")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", choices=["app", "dmg"], default="app")
    args = parser.parse_args()
    try:
        build_dmg() if args.action == "dmg" else build_app()
    finally:
        shutil.rmtree(STAGING, ignore_errors=True)  # never leave a half-built app behind
    return 0


if __name__ == "__main__":
    os.umask(0o022)
    raise SystemExit(main())

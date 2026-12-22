"""Third-party notices for the packaged app: every bundled component with its license text."""
from __future__ import annotations

from email.parser import Parser
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
LICENSE = re.compile(r"^(licen[cs]e|copying|notice|copyright|unlicense)", re.I)
RULE = "=" * 80


def texts(folder: Path, names: list[str] | None = None) -> list[str]:
    paths = [folder / name for name in names] if names else sorted(folder.iterdir())
    return [path.read_text(encoding="utf-8", errors="replace").strip()
            for path in paths if path.is_file() and (names or LICENSE.match(path.name))]


def python_packages(site: Path) -> list[tuple]:
    found = []
    for info in sorted(site.glob("*.dist-info")):
        meta = Parser().parsestr((info / "METADATA").read_text(encoding="utf-8"), headersonly=True)
        label = meta["License-Expression"] or "; ".join(
            line.rsplit(" :: ", 1)[-1] for line in meta.get_all("Classifier", []) if line.startswith("License ::")
        ) or (meta["License"] or "").split("\n")[0]
        links = [line.split(",", 1)[-1].strip() for line in meta.get_all("Project-URL", [])]
        files = sorted(path for path in info.rglob("*") if path.is_file() and
                       (LICENSE.match(path.name) or "licenses" in path.relative_to(info).parts))
        found.append((meta["Name"], meta["Version"], label, meta["Home-page"] or next(iter(links), ""),
                      [path.read_text(encoding="utf-8", errors="replace").strip() for path in files]))
    return found


def web_packages() -> list[tuple]:
    """The runtime dependencies of the Web UI, as locked."""
    packages = json.loads((ROOT / "frontend/package-lock.json").read_text())["packages"]
    found = []
    for place, item in sorted(packages.items()):
        folder = ROOT / "frontend" / place
        if place and not item.get("dev") and folder.is_dir():
            repository = json.loads((folder / "package.json").read_text()).get("repository") or ""
            found.append((place.rsplit("node_modules/", 1)[-1], item["version"], str(item.get("license", "")),
                          repository.get("url", "") if isinstance(repository, dict) else repository, texts(folder)))
    return found


def crates(env: dict[str, str]) -> list[tuple]:
    """The crates linked into the window program: normal dependencies only."""
    result = subprocess.run(["cargo", "metadata", "--format-version", "1", "--locked", "--offline", "--filter-platform",
                             "aarch64-apple-darwin", "--manifest-path", str(ROOT / "desktop/macos/src-tauri/Cargo.toml")],
                            env=env, capture_output=True, text=True, check=True)
    data = json.loads(result.stdout)
    packages = {item["id"]: item for item in data["packages"]}
    nodes = {item["id"]: item for item in data["resolve"]["nodes"]}
    root = data["resolve"]["root"]
    seen, queue = {root}, [root]
    while queue:
        for edge in nodes[queue.pop()]["deps"]:
            if any(kind["kind"] is None for kind in edge["dep_kinds"]) and edge["pkg"] not in seen:
                seen.add(edge["pkg"])
                queue.append(edge["pkg"])
    chosen = sorted((packages[key] for key in seen - {root}), key=lambda item: (item["name"], item["version"]))
    return [(item["name"], item["version"], item["license"] or "", item["repository"] or "",
             texts(Path(item["manifest_path"]).parent)) for item in chosen]


def write(python: Path, target: Path, env: dict[str, str]) -> None:
    """python: the interpreter folder inside the app, with its site-packages installed."""
    library = python / "lib/python3.12"
    sections = [("Python runtime", [("Python", "3.12", "PSF-2.0", "https://www.python.org", texts(library, ["LICENSE.txt"]))]),
                ("Python packages", python_packages(library / "site-packages")),
                ("Web UI packages", web_packages()),
                ("Client logos", [("@lobehub/icons-static-svg", "1.101.0", "MIT", "https://github.com/lobehub/lobe-icons",
                                   texts(ROOT / "frontend/src/assets/clients"))]),
                ("Rust crates", crates(env))]
    lines = ["Superme includes the third-party software listed below, under the licenses given with each entry.",
             "Where a package ships no license file, its license is named and its source linked."]
    for title, entries in sections:
        lines += ["", RULE, title.upper(), RULE]
        for name, version, label, link, bodies in entries:
            lines += ["", f"{name} {version}", f"License: {label or 'see below'}", *([f"Source: {link}"] if link else [])]
            for body in bodies:
                lines += ["", body]
            lines += ["", "-" * 80]
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")

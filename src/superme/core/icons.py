"""P9 (user 2026-11-03): a logo for an MCP server or a skill, found from where it came from.

The caller first uses the server's own MCP icon. Then: the GitHub organization that publishes the package
or skill (personal accounts give no icon, so the UI shows a letter), and for a remote server the favicon of
its site. Every lookup is best effort with a short timeout; any failure means no icon.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import threading
from urllib.parse import urlsplit

import httpx2

TIMEOUT = 5.0
_GITHUB = re.compile(r"github\.com[/:]([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9_.-]+)")
# Launchers run someone else's package; their own package (npm, uv) is not the server's publisher.
_LAUNCHERS = {"npx", "node", "bunx", "bun", "pnpm", "deno", "uvx", "uv", "pipx", "python", "python3", "docker"}
_owners: dict[str, str | None] = {}  # GitHub owner -> organization avatar URL, or None for a person
_lock = threading.Lock()


def _read(path: Path, limit: int = 262144) -> str:
    try:
        with open(path, "rb") as handle:
            return handle.read(limit).decode("utf-8", "ignore")
    except OSError:
        return ""


def _owner(text: str, names: set[str] | None = None) -> str | None:
    """The first GitHub owner in text; with names, only of a repository so named."""
    for owner, repo in _GITHUB.findall(text):
        if names is None or repo.removesuffix(".git").lower() in names:
            return owner
    return None


def _organization_avatar(owner: str) -> str | None:
    with _lock:
        if owner in _owners:
            return _owners[owner]
    try:
        with httpx2.Client(timeout=TIMEOUT, follow_redirects=False) as client:
            response = client.get(f"https://api.github.com/users/{owner}", headers={"Accept": "application/vnd.github+json"})
        data = response.json() if response.status_code == 200 else None
    except Exception:
        return None  # not remembered: the next test tries again
    if not isinstance(data, dict):
        return None
    avatar = data.get("avatar_url") if data.get("type") == "Organization" else None
    avatar = avatar if isinstance(avatar, str) and avatar.startswith("https://") else None
    with _lock:
        _owners[owner] = avatar
    return avatar


def _package_text(paths: list[Path]) -> str:
    """Repository links of the npm package or the Python package an executable or script belongs to."""
    texts = []
    for start in paths:
        try:
            path = start.resolve()
        except OSError:
            continue
        for parent in list(path.parents)[:6]:
            manifest = parent / "package.json"
            if manifest.is_file():
                try:
                    data = json.loads(_read(manifest))
                except ValueError:
                    data = {}
                repository = data.get("repository") if isinstance(data, dict) else None
                texts.append(repository.get("url", "") if isinstance(repository, dict) else str(repository or ""))
                texts.append(str(data.get("homepage") or "") if isinstance(data, dict) else "")
                break
            if (parent / "pyvenv.cfg").is_file():
                for entries in parent.glob("lib/python*/site-packages/*.dist-info/entry_points.txt"):
                    if re.search(rf"^{re.escape(path.name)}\s*=", _read(entries), re.M):
                        texts.append(_read(entries.with_name("METADATA")))
                break
    return "\n".join(str(text) for text in texts)


def _site_icon(url: str) -> str | None:
    """The favicon of a remote server's site (mcp.example.com -> example.com), if it serves one."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https" or "." not in host or re.fullmatch(r"[\d.]+", host):
        return None
    labels = host.split(".")
    if len(labels) > 2 and labels[0] in {"mcp", "api"}:
        labels = labels[1:]
    try:
        with httpx2.Client(timeout=TIMEOUT, follow_redirects=True, max_redirects=3) as client:
            response = client.get(f"https://{'.'.join(labels)}/favicon.ico")
    except Exception:
        return None
    final = str(response.url)
    if response.status_code == 200 and response.headers.get("content-type", "").startswith("image/") and final.startswith("https://"):
        return final
    return None


def mcp_icon(config: dict, website: str | None) -> str | None:
    """For a server that sent no icon: its publisher's organization logo, or its site's favicon."""
    text = website or ""
    if config.get("transport") == "stdio":
        paths = [Path(arg) for arg in config.get("args", []) if arg.startswith("/")]
        command = shutil.which(config.get("command", ""))
        command = None if command is None or Path(command).name in _LAUNCHERS else command
        text += "\n" + _package_text(paths + ([Path(command)] if command else []))
    owner = _owner(text)
    if owner:
        return _organization_avatar(owner)
    if config.get("transport") == "streamable-http":
        return _site_icon(website or config.get("url", ""))
    return None


def skill_icon(source: Path, name: str) -> str | None:
    """A skill's publisher logo, from a link to its own GitHub repository in SKILL.md or the README."""
    text = _read(source / "SKILL.md") + "\n" + _read(source / "README.md")
    owner = _owner(text, {name.lower(), source.name.lower()})
    return _organization_avatar(owner) if owner else None

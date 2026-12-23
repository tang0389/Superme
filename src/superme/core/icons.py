"""A logo for an MCP server or a skill, found from where it came from.

The caller first uses the server's own MCP icon. Then: the GitHub organization that publishes the package
or skill (personal accounts give no icon, so the UI shows a letter), and for a remote server the favicon of
its site. Every lookup is best effort with a short timeout; any failure means no icon. Addresses come from others (a server's
own icon, a redirect), so each hop must be https on a public host.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import socket
import threading
from urllib.parse import urljoin, urlsplit

import httpx2

TIMEOUT = 5.0
_GITHUB = re.compile(r"github\.com[/:]([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9_.-]+)")
# Launchers run someone else's package; their own package (npm, uv) is not the server's publisher.
_LAUNCHERS = {"npx", "node", "bunx", "bun", "pnpm", "deno", "uvx", "uv", "pipx", "python", "python3", "docker"}
_PROXY_DNS = ipaddress.ip_network("198.18.0.0/15")  # a test range; local proxies answer every name with an address from it
_owners: dict[str, str | None] = {}  # GitHub owner -> organization avatar URL, or None for a person
_lock = threading.Lock()


def _public(url: str) -> bool:
    """https on a host whose every address is on the internet: not this Mac, its network or a cloud's metadata service."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return False
    for *_, address in socket.getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM):
        ip = ipaddress.ip_address(address[0].split("%")[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if (not ip.is_global or ip.is_multicast) and ip not in _PROXY_DNS:
            return False
    return True


def _fetch(url: str) -> tuple[str, str, bytes]:
    """The final address, content type and body (at most 1 MiB) of a public https address; no credentials, at most 3 redirects."""
    with httpx2.Client(timeout=TIMEOUT, follow_redirects=False) as client:
        for _ in range(4):
            if not _public(url):
                raise ValueError
            with client.stream("GET", url) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers["location"])
                    continue
                if response.status_code != 200:
                    raise ValueError
                body = b""
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > MAX_IMAGE:
                        raise ValueError
                return url, response.headers.get("content-type", ""), body
    raise ValueError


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
        final, media, _ = _fetch(f"https://{'.'.join(labels)}/favicon.ico")
    except Exception:
        return None
    return final if media.startswith("image/") else None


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


# Every official icon is downloaded once into <data>/image-cache and shown from there;
# Settings' Clear cache (Cached images) removes them and the next view downloads them again.
CACHE = "image-cache"
MAX_IMAGE = 1_048_576
_failed: set[str] = set()  # failed downloads are tried again after a restart or Clear cache


def site_icon(address: str) -> str | None:
    """The favicon URL the UI shows for an API connection (api.example.com -> example.com/favicon.ico)."""
    parts = urlsplit(address)
    host = parts.hostname or ""
    if parts.scheme != "https" or "." not in host or re.fullmatch(r"[\d.]+", host):
        return None
    labels = host.split(".")
    if len(labels) > 2 and labels[0] in {"api", "mcp", "gateway"}:
        labels = labels[1:]
    return f"https://{'.'.join(labels)}/favicon.ico"


def _media(body: bytes) -> str | None:
    if body.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if body.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if body[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "image/webp"
    if body[:4] == b"\x00\x00\x01\x00":
        return "image/x-icon"
    head = body[:2048].lstrip().lower()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in head):
        return "image/svg+xml"
    return None


def cached(data: Path, src: str) -> tuple[bytes, str] | None:
    """The image at an https src: from the cache, else downloaded and kept."""
    path = data / CACHE / hashlib.sha256(src.encode()).hexdigest()
    try:
        body = path.read_bytes()
    except OSError:
        body = b""
    if (media := _media(body)) is not None:
        return body, media
    with _lock:
        if src in _failed:
            return None
    try:
        body = _fetch(src)[2]
        media = _media(body)
        if media is None:
            raise ValueError
    except Exception:
        with _lock:
            _failed.add(src)
        return None
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        part = path.with_name(f"{path.name}.{threading.get_ident()}.part")
        part.write_bytes(body)
        os.replace(part, path)
    except OSError:
        pass  # shown this time, downloaded again next time
    return body, media


def forget() -> None:
    """After Clear cache: failed downloads are tried again at once."""
    with _lock:
        _failed.clear()

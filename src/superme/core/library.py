"""Registered local folders, read-only: browse, read and on-demand search; nothing is written into them."""

from __future__ import annotations

import hashlib
import os
import re
import stat as modes
import time
import unicodedata
from datetime import datetime, timezone
from html.parser import HTMLParser
from uuid import uuid4

from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from .errors import HubError, validation_error
from .mcp_manager import conflict
from .registry import _id, _now, _version
from .store import library_folders

MAX_NAME, MAX_DESCRIPTION, MAX_PATH, MAX_RULES = 64, 500, 4096, 200
CHUNK = 32 * 1024
TEXT_MAX = 16 * 1024 * 1024
IMAGE_MAX = 10 * 1024 * 1024
PDF_MAX = 64 * 1024 * 1024
SEARCH_FILE_MAX = 2 * 1024 * 1024
BROWSE_MAX, GUIDE_MAX, PDF_PAGES = 500, 16 * 1024, 20
QUERY_MAX, SEARCH_LIMIT, SEARCH_MAX, SNIPPET, SEARCH_SECONDS = 200, 20, 100, 200, 10.0
FIND_SECONDS = 10.0  # for all the moved files one read looks for
IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
GUIDES = ("agents.md", "readme.md", "index.md")
FIELDS = ("id", "name", "path", "description", "excluded", "included", "version", "created_at", "updated_at")
_ANCHOR = re.compile(r"""\b(?:id|name)\s*=\s*["']([^"']+)["']""")
_HEADING = re.compile(r"(#{1,6})\s+")  # the title is cut with string methods; the old one-regex form backtracked for seconds
_PAGES = re.compile(r"(\d{1,6})(?:\s*-\s*(\d{1,6}))?\Z")
_BLOCKS = {"p", "div", "br", "li", "ul", "ol", "tr", "table", "section", "article", "header", "footer", "pre",
           "blockquote", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "dt", "dd", "figure", "figcaption", "main", "nav"}


def folder_missing() -> HubError:
    return HubError("not_found", "Library folder was not found.", 404)


def path_missing() -> HubError:
    return HubError("not_found", "Path not found in this folder.", 404)


def _text(value, maximum: int, *, empty: bool = False) -> str:
    if not isinstance(value, str) or "\x00" in value or len(value) > maximum:
        raise validation_error()
    value = value.strip()
    if not value and not empty:
        raise validation_error()
    return value


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _state(joined: str, folder: dict, *, strict: bool = False) -> bool:
    """True when the nearest rule at (strict: above) the folded path hides it; no rule means visible."""
    best, hidden = -1, False
    for items, value in ((folder.get("excluded") or (), True), (folder.get("included") or (), False)):
        for item in items:
            rule = _fold(item)
            if (rule == joined and not strict or joined.startswith(rule + "/")) and len(rule) > best:
                best, hidden = len(rule), value
    return hidden


def _hidden(relative: str, folder: dict, agents: bool) -> bool:
    """Dot segments are hidden from everyone. For Agents a path is also hidden when its nearest rule hides it and no
    visible rule lies below it (a visible node keeps the folders above it visible)."""
    parts = [part for part in relative.split(os.sep) if part not in ("", ".")]
    if any(part.startswith(".") for part in parts):
        return True
    joined = _fold("/".join(parts))
    if not agents or not joined or not _state(joined, folder):
        return False
    return not any(_fold(item).startswith(joined + "/") for item in folder.get("included") or ())


def _fold(text: str) -> str:
    """macOS volumes ignore case and Unicode normalisation, so 'Résumé' (NFC or NFD) and 'RÉSUMÉ' are one name."""
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", text).casefold())


def _inside(folder: dict, path: str, agents: bool = True) -> bool:
    root, target = folder["path"], os.path.realpath(path)
    if os.path.commonpath([root, target]) != root:
        return False
    return not _hidden(os.path.relpath(target, root), folder, agents) and not _hidden(os.path.relpath(path, root), folder, agents)


def resolve(folder: dict, relative, agents: bool = True) -> str:
    """Absolute real path inside the folder; escapes and paths hidden from this reader are treated as missing."""
    if relative is None:
        relative = ""
    if not isinstance(relative, str) or "\x00" in relative or len(relative) > MAX_PATH:
        raise validation_error()
    root = folder["path"]
    lexical = os.path.normpath(relative.strip().lstrip("/") or ".")
    target = os.path.realpath(os.path.join(root, lexical))
    if os.path.commonpath([root, target]) != root or not os.path.exists(target):
        raise path_missing()
    if _hidden(lexical, folder, agents) or _hidden(os.path.relpath(target, root), folder, agents):
        raise path_missing()
    if agents and folder.get("excluded") and not relative.isascii() and _hidden_file(target, folder):
        raise path_missing()
    return target


def _hidden_file(target: str, folder: dict) -> bool:
    """The hiding rules by file identity: whatever other spelling the volume takes for a hidden name leads to the same file."""
    def identity(path):
        try:
            found = os.stat(path)
            return found.st_dev, found.st_ino
        except OSError:
            return None

    root, marks = folder["path"], {}
    for items, value in ((folder.get("excluded") or (), True), (folder.get("included") or (), False)):
        marks |= {identity(os.path.join(root, item)): value for item in items}
    marks.pop(None, None)
    if os.path.isdir(target) and any(os.path.commonpath([target, os.path.realpath(os.path.join(root, item))]) == target
                                     for item in folder.get("included") or ()):
        return False  # a visible path below it keeps it visible
    while target != root:
        if (mark := identity(target)) in marks:
            return marks[mark]
        target = os.path.dirname(target)
    return False


def hidden_from_agents(folder: dict, relative) -> bool:
    """For a path the Web UI can read: whether Agents would be told it does not exist."""
    try:
        resolve(folder, relative)
    except HubError:
        return True
    return False


def fingerprint(path: str) -> dict:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
        stat = os.fstat(handle.fileno())
    return {"sha256": digest.hexdigest(), "size": stat.st_size, "mtime": stat.st_mtime_ns}


class Finder:
    """Files of one content in any registered folder, hidden ones too (shared by the graph and the wiki); one stat-only walk
    per read, then only files of the same size are hashed. After FIND_SECONDS it finds no more: what it did not reach counts as
    missing until the next read."""

    def __init__(self, folders: list[dict]):
        self.folders, self.sizes, self.hashes, self.left = folders, None, {}, FIND_SECONDS

    def copies(self, size: int, sha256: str) -> list[tuple[dict, str, int]]:
        started = time.monotonic()
        try:
            return self._copies(size, sha256, started + self.left)
        finally:
            self.left -= time.monotonic() - started

    def _copies(self, size: int, sha256: str, deadline: float) -> list[tuple[dict, str, int]]:
        if self.sizes is None:
            self.sizes = {}
            for folder in self.folders:
                for directory, _, names in os.walk(folder["path"]):
                    if time.monotonic() > deadline:
                        break
                    for name in names:
                        path = os.path.join(directory, name)
                        try:
                            stat = os.stat(path)
                        except OSError:
                            continue
                        if not modes.S_ISREG(stat.st_mode):
                            continue
                        self.sizes.setdefault(stat.st_size, []).append((folder, path, stat.st_mtime_ns))
        found = []
        for folder, path, mtime in self.sizes.get(size, []):
            if path not in self.hashes:
                if time.monotonic() > deadline:
                    break
                try:
                    self.hashes[path] = fingerprint(path)["sha256"]
                except OSError:
                    self.hashes[path] = None
            if self.hashes[path] == sha256:
                found.append((folder, os.path.relpath(path, folder["path"]), mtime))
        return found


def excluded_paths(value) -> list[str]:
    """Up to 200 paths relative to the folder, normalised to 'a/b' form."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_RULES:
        raise validation_error()
    result: list[str] = []
    for item in value:
        item = _text(item, 512).rstrip("/")
        normal = os.path.normpath(item).replace(os.sep, "/")
        if not item or normal in (".", "..") or normal.startswith("../") or os.path.isabs(item):
            raise validation_error()
        if _fold(normal) not in {_fold(existing) for existing in result}:  # case and Unicode variants are one path
            result.append(normal)
    return result


def rules(excluded, included) -> dict:
    """Valid hidden and visible paths, never both, at most 200 in all, without rules that repeat the state
    already inherited from above (each list keeps its order)."""
    excluded, included = excluded_paths(excluded), excluded_paths(included)
    if len(excluded) + len(included) > MAX_RULES or {_fold(item) for item in excluded} & {_fold(item) for item in included}:
        raise validation_error()
    kept: dict = {"excluded": [], "included": []}
    for hidden, item in sorted([(True, item) for item in excluded] + [(False, item) for item in included],
                               key=lambda pair: pair[1].count("/")):
        if _state(_fold(item), kept, strict=True) != hidden:
            kept["excluded" if hidden else "included"].append(item)
    return {"excluded": [item for item in excluded if item in kept["excluded"]],
            "included": [item for item in included if item in kept["included"]]}


def kind_of(path: str) -> str:
    try:
        if not modes.S_ISREG(os.stat(path).st_mode):
            return "binary"  # opening a named pipe would wait for a writer
    except OSError:
        return "binary"
    extension = os.path.splitext(path)[1].lower()
    if extension == ".pdf":
        return "pdf"
    if extension in IMAGES:
        return "image"
    if extension in (".html", ".htm"):
        return "html"
    try:
        with open(path, "rb") as handle:
            head = handle.read(8192)
    except OSError:
        return "binary"
    if b"\x00" in head:
        return "binary"
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as exc:
        if exc.start < len(head) - 3:  # a multi-byte character cut by the 8 KiB window is still text
            return "binary"
    return "text"


class _HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "template"):
            self.skip += 1
            return
        if tag in _BLOCKS:
            self.parts.append("\n")
        names = [value for key, value in attrs if key in ("id", "name") and value and '"' not in value]
        if names and not self.skip:  # keep anchors addressable after the tags are gone
            self.parts.append("".join(f'<a id="{name}"></a>' for name in names) + "\n")
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6") and not self.skip:
            self.parts.append("#" * int(tag[1]) + " ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "template"):
            self.skip = max(0, self.skip - 1)
        elif tag in _BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(re.sub(r"\s+", " ", data))


def html_text(source: str) -> str:
    parser = _HTMLText()
    parser.feed(source)
    parser.close()
    lines = [line.strip() for line in "".join(parser.parts).split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _cut(text: str, limit: int) -> str:
    return text.encode("utf-8")[:limit].decode("utf-8", "ignore")


def _cut_marked(text: str, unit: str) -> str:
    mark = f" [cut here: this {unit} is longer than {CHUNK // 1024} KiB, the rest is not shown]"
    return _cut(text, CHUNK - len(mark) - 1) + mark


def _heading(line: str) -> tuple[int, str] | None:
    """A Markdown heading's level and title, closing #s and surrounding spaces removed."""
    match = _HEADING.match(line)
    return (len(match.group(1)), line[match.end():].rstrip().rstrip("#").rstrip()) if match else None


def _structure(lines: list[str]) -> list[tuple[int, bool]]:
    """Per line: Markdown heading level (0 when none) and whether it carries an id/name anchor; fenced code is inert."""
    marks, fenced = [], False
    for line in lines:
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            marks.append((0, False))
            continue
        heading = None if fenced else _heading(line)
        marks.append((heading[0] if heading else 0, not fenced and bool(_ANCHOR.search(line))))
    return marks


def _section(lines: list[str], anchor: str) -> tuple[int, int]:
    """Start index and exclusive end of the anchor's section."""
    marks = _structure(lines)
    for index, line in enumerate(lines):
        level, has_anchor = marks[index]
        by_id = has_anchor and anchor in _ANCHOR.findall(line)
        title = _heading(line)[1] if level else ""
        if by_id or (level and (title == anchor or title.startswith((anchor + " ", anchor + "·")))):
            break
    else:
        raise HubError("anchor_not_found", "Anchor not found.", 404)
    scan = index + 1
    if not level:  # an id anchor on its own line takes the level of the heading that follows it
        for offset in range(index + 1, len(lines)):
            if marks[offset][1]:
                return index, offset
            if marks[offset][0]:
                level, scan = marks[offset][0], offset + 1
                break
    for offset in range(scan, len(lines)):
        following, has_anchor = marks[offset]
        if has_anchor or (following and level and following <= level):
            return index, offset
    return index, len(lines)


def _lines(lines: list[str], start: int, stop: int) -> tuple[str, int, bool]:
    """Whole lines from start (0-based) up to CHUNK bytes; returns the text, the exclusive end, and whether a longer line was cut."""
    taken: list[str] = []
    used, end, cut = 0, start, False
    while end < stop:
        size = len(lines[end].encode("utf-8")) + 1
        if taken and used + size > CHUNK:
            break
        cut = cut or size > CHUNK
        taken.append(lines[end] if size <= CHUNK else _cut_marked(lines[end], "line"))
        used += min(size, CHUNK)
        end += 1
    return "\n".join(taken), end, cut


def _pages(value, count: int) -> tuple[int, int]:
    if value is None:
        return 1, min(count, PDF_PAGES)
    match = _PAGES.match(value.strip()) if isinstance(value, str) else None
    if match is None:
        raise validation_error()
    first = int(match.group(1))
    last = int(match.group(2) or first)
    if first < 1 or last < first or first > count:
        raise validation_error()
    return first, min(last, count, first + PDF_PAGES - 1)


class Library:
    """Synchronous operations; callers run them off the event loop."""

    def __init__(self, runtime):
        self.runtime = runtime

    @property
    def store(self):
        if not self.runtime.started or self.runtime._store is None:
            raise HubError("not_ready", "Backend is not ready.", 503)
        return self.runtime._store

    # ----- registration -----

    def list(self) -> list[dict]:
        with self.store.transaction() as connection:
            rows = connection.execute(select(library_folders).order_by(library_folders.c.name)).mappings().all()
        return [{key: row[key] for key in FIELDS} for row in rows]

    def get(self, folder_id: str) -> dict:
        with self.store.transaction() as connection:
            row = connection.execute(select(library_folders).where(library_folders.c.id == _id(folder_id))).mappings().first()
        if row is None:
            raise folder_missing()
        return {key: row[key] for key in FIELDS}

    def by_name(self, name) -> dict:
        if not isinstance(name, str):
            raise validation_error()
        for folder in self.list():
            if folder["name"] == name:
                return folder
        raise folder_missing()

    @staticmethod
    def _exists() -> HubError:
        return HubError("folder_exists", "A folder with the same name or path is already registered.", 409)

    def create(self, payload: dict) -> dict:
        raw = _text(payload.get("path"), MAX_PATH)
        if not os.path.isabs(raw):
            raise HubError("folder_invalid", "Folder path must be an absolute path to a readable directory.", 422)
        path = os.path.realpath(raw)
        if not os.path.isdir(path) or not os.access(path, os.R_OK | os.X_OK):
            raise HubError("folder_invalid", "Folder path must be an absolute path to a readable directory.", 422)
        name = _text(payload["name"], MAX_NAME) if payload.get("name") is not None else (os.path.basename(path) or "root")[:MAX_NAME]
        description = _text(payload.get("description") or "", MAX_DESCRIPTION, empty=True)
        now = _now()
        row = {"id": str(uuid4()), "name": name, "path": path, "description": description,
               **rules(payload.get("excluded"), None), "version": 1, "created_at": now, "updated_at": now}
        try:
            with self.store.transaction(write=True) as connection:
                taken = connection.execute(select(library_folders.c.id).where(
                    (library_folders.c.name == name) | (library_folders.c.path == path))).first()
                if taken is not None:
                    raise self._exists()
                connection.execute(insert(library_folders).values(**row))
        except IntegrityError:
            raise self._exists() from None
        return row

    def update(self, folder_id: str, expected_version: int, changes: dict) -> dict:
        _version(expected_version)
        folder_id = _id(folder_id)
        values = {}
        if changes.get("name") is not None:
            values["name"] = _text(changes["name"], MAX_NAME)
        if changes.get("description") is not None:
            values["description"] = _text(changes["description"], MAX_DESCRIPTION, empty=True)
        ruled = changes.get("excluded") is not None or changes.get("included") is not None
        if not values and not ruled:
            raise validation_error()
        with self.store.transaction(write=True) as connection:
            current = connection.execute(select(library_folders).where(library_folders.c.id == folder_id)).mappings().first()
            if current is None:
                raise folder_missing()
            if current["version"] != expected_version:
                raise conflict()
            if ruled:
                values.update(rules(*(current[key] if changes.get(key) is None else changes[key] for key in ("excluded", "included"))))
            if "name" in values and connection.execute(select(library_folders.c.id).where(
                    library_folders.c.name == values["name"], library_folders.c.id != folder_id)).first() is not None:
                raise self._exists()
            row = connection.execute(update(library_folders).where(library_folders.c.id == folder_id)
                                     .values(**values, version=current["version"] + 1, updated_at=_now())
                                     .returning(*library_folders.c)).mappings().first()
        return {key: row[key] for key in FIELDS}

    def set_hidden(self, folder_id: str, expected_version: int, path, hidden) -> dict:
        """Hide or show a path and everything below it; showing it keeps the folders above it visible."""
        _version(expected_version)
        if type(hidden) is not bool:
            raise validation_error()
        folder = self.get(folder_id)
        resolve(folder, path, agents=False)
        relative = os.path.normpath((path or "").strip().lstrip("/") or ".").replace(os.sep, "/")
        if relative in ("", "."):
            raise path_missing()
        folded = _fold(relative)
        with self.store.transaction(write=True) as connection:
            current = connection.execute(select(library_folders).where(library_folders.c.id == folder["id"])).mappings().first()
            if current is None:
                raise folder_missing()
            if current["version"] != expected_version:
                raise conflict()
            kept = {key: [item for item in current[key] if not (_fold(item) == folded or _fold(item).startswith(folded + "/"))]
                    for key in ("excluded", "included")}
            if _state(folded, kept, strict=True) != hidden:  # a rule only where the parent's state differs
                kept["excluded" if hidden else "included"].append(relative)
            kept = rules(kept["excluded"], kept["included"])  # the same checks as PATCH (path form, 512 characters, 200 rules)
            row = connection.execute(update(library_folders).where(library_folders.c.id == folder["id"])
                                     .values(**kept, version=current["version"] + 1, updated_at=_now())
                                     .returning(*library_folders.c)).mappings().first()
        return {key: row[key] for key in FIELDS}

    def delete(self, folder_id: str, expected_version: int) -> None:
        _version(expected_version)
        folder_id = _id(folder_id)
        with self.store.transaction(write=True) as connection:
            current = connection.execute(select(library_folders).where(library_folders.c.id == folder_id)).mappings().first()
            if current is None:
                raise folder_missing()
            if current["version"] != expected_version:
                raise conflict()
            connection.execute(delete(library_folders).where(library_folders.c.id == folder_id))

    # ----- read-only access -----

    def browse(self, folder: dict, path=None, offset=0, *, agents: bool = True) -> dict:
        """agents=False is the Web UI: it also sees paths hidden from Agents, each marked `hidden`."""
        if type(offset) is not int or offset < 0:
            raise validation_error()
        root = folder["path"]
        target = resolve(folder, path, agents)
        if not os.path.isdir(target):
            raise path_missing()
        entries, guide = [], None
        try:
            listing = list(os.scandir(target))
        except OSError:
            raise path_missing() from None
        for item in listing:
            if item.name.startswith(".") or not _inside(folder, item.path, agents):
                continue
            try:
                stat = item.stat()
                is_dir = item.is_dir()
            except OSError:
                continue
            if is_dir:
                entry = {"name": item.name, "type": "dir", "modified": _iso(stat.st_mtime)}
            else:
                entry = {"name": item.name, "type": "file", "kind": kind_of(item.path), "size": stat.st_size,
                         "modified": _iso(stat.st_mtime)}
            if not agents:
                entry["hidden"] = not _inside(folder, item.path)
            entries.append(entry)
        entries.sort(key=lambda entry: (entry["type"] != "dir", entry["name"].casefold(), entry["name"]))
        files = {entry["name"].lower(): entry["name"] for entry in entries if entry["type"] == "file"}
        for candidate in GUIDES:
            if candidate in files:
                if not os.path.isfile(os.path.join(target, files[candidate])):
                    break
                try:
                    with open(os.path.join(target, files[candidate]), "rb") as handle:
                        guide = {"name": files[candidate], "text": handle.read(GUIDE_MAX).decode("utf-8", "ignore")}
                except OSError:
                    pass
                break
        relative = "" if target == root else os.path.relpath(target, root).replace(os.sep, "/")
        result = {"folder": folder["name"], "path": relative,
                  "entries": entries[offset:offset + BROWSE_MAX], "truncated": offset + BROWSE_MAX < len(entries)}
        if not agents:
            result["hidden"] = hidden_from_agents(folder, path)
        if guide is not None:
            result["guide"] = guide
        return result

    def read(self, folder: dict, path, *, start_line=None, anchor=None, pages=None, agents: bool = True) -> tuple[dict, bytes | None]:
        """The read result plus raw image bytes when the file is returned as an image."""
        try:
            result, data = self._read(folder, path, start_line=start_line, anchor=anchor, pages=pages, agents=agents)
            return (result if agents else dict(result, hidden=hidden_from_agents(folder, path))), data
        except OSError:  # unreadable files are missing; the OS error (with its path) never reaches logs
            raise path_missing() from None

    def _read(self, folder: dict, path, *, start_line=None, anchor=None, pages=None, agents=True) -> tuple[dict, bytes | None]:
        target = resolve(folder, path, agents)
        if not os.path.isfile(target):
            raise path_missing()
        relative = os.path.relpath(target, folder["path"]).replace(os.sep, "/")
        stat = os.stat(target)
        kind = kind_of(target)
        meta = {"folder": folder["name"], "path": relative, "kind": kind, "size": stat.st_size, "modified": _iso(stat.st_mtime)}
        if kind == "image":
            if stat.st_size > IMAGE_MAX:
                return meta, None
            with open(target, "rb") as handle:
                data = handle.read()
            mime = IMAGES[os.path.splitext(target)[1].lower()]
            return {"folder": folder["name"], "path": relative, "kind": "image", "size": len(data), "mime_type": mime}, data
        if kind == "pdf":
            return self._pdf(meta, target, pages), None
        if kind not in ("text", "html") or stat.st_size > TEXT_MAX:
            return meta, None
        with open(target, "rb") as handle:
            source = handle.read().decode("utf-8", "replace")
        text = html_text(source) if kind == "html" else source
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if len(lines) > 1 and lines[-1] == "":
            lines.pop()  # a final newline ends the last line; it does not start another
        if anchor is not None:
            if start_line is not None:
                raise validation_error()
            start, stop = _section(lines, _text(anchor, MAX_DESCRIPTION))
        else:
            # Past the last line is an error, as a page past the last PDF page already is.
            if start_line is not None and (type(start_line) is not int or not 1 <= start_line <= len(lines)):
                raise validation_error()
            start, stop = (start_line or 1) - 1, len(lines)
        body, end, cut = _lines(lines, min(start, len(lines)), stop)
        return {"folder": folder["name"], "path": relative, "kind": kind, "total_lines": len(lines), "start_line": start + 1,
                "end_line": end, "text": body, "next_start_line": end + 1 if end < stop else None, **({"truncated": True} if cut else {})}, None

    @staticmethod
    def _pdf(meta: dict, target: str, pages) -> dict:
        from pypdf import PdfReader

        if meta["size"] > PDF_MAX:
            raise HubError("pdf_too_large", "This PDF is over 64 MiB; its text is not read.", 422)
        try:
            reader = PdfReader(target)
            if reader.is_encrypted:
                raise ValueError()
            count = len(reader.pages)
        except Exception:
            raise HubError("pdf_unreadable", "PDF text could not be extracted.", 422) from None
        first, last = _pages(pages, count)
        parts, used, end, cut = [], 0, first - 1, False
        for number in range(first, last + 1):
            try:
                text = f"--- page {number} ---\n" + (reader.pages[number - 1].extract_text() or "")
            except Exception:
                raise HubError("pdf_unreadable", "PDF text could not be extracted.", 422) from None
            size = len(text.encode("utf-8")) + 1
            if parts and used + size > CHUNK:
                break
            cut = cut or size > CHUNK
            parts.append(text if size <= CHUNK else _cut_marked(text, "page"))
            used += size
            end = number
        return dict(meta, page_count=count, start_page=first, end_page=end, text="\n".join(parts),
                    next_page=end + 1 if end < count else None, **({"truncated": True} if cut else {}))

    def search(self, folders: list[dict], query, path=None, limit=SEARCH_LIMIT, *, agents: bool = True) -> dict:
        terms = _text(query, QUERY_MAX).casefold().split()
        if type(limit) is not int or not 1 <= limit <= SEARCH_MAX:
            raise validation_error()
        deadline = time.monotonic() + SEARCH_SECONDS
        files: list[tuple[dict, str, str, dict]] = []
        truncated = False
        for folder in folders:
            root = folder["path"]
            try:
                start = resolve(folder, path, agents)
            except HubError:
                if len(folders) == 1:
                    raise
                continue  # an unmounted folder does not break a search across all folders
            for directory, subdirectories, names in os.walk(start):
                if time.monotonic() > deadline:
                    truncated = True
                    break
                subdirectories[:] = sorted(name for name in subdirectories
                                           if not name.startswith(".") and _inside(folder, os.path.join(directory, name), agents))
                for name in sorted(names):
                    full = os.path.join(directory, name)
                    if not name.startswith(".") and _inside(folder, full, agents):
                        mark = {} if agents else {"hidden": not _inside(folder, full)}
                        files.append((folder, full, os.path.relpath(full, root).replace(os.sep, "/"), mark))
        hits, scanned = [], 0
        for folder, _, relative, mark in files:
            if all(term in relative.casefold() for term in terms):
                hits.append({"folder": folder["name"], "path": relative, "kind": "name", **mark})
                if len(hits) >= limit:
                    return {"hits": hits, "truncated": True, "scanned_files": scanned}
        for folder, full, relative, mark in files:
            if time.monotonic() > deadline:
                truncated = True
                break
            try:
                if kind_of(full) != "text" or os.path.getsize(full) > SEARCH_FILE_MAX:
                    continue
                with open(full, "rb") as handle:
                    content = handle.read().decode("utf-8", "replace")
            except OSError:
                continue
            scanned += 1
            for number, line in enumerate(content.replace("\r\n", "\n").replace("\r", "\n").split("\n"), 1):
                folded = line.casefold()
                if all(term in folded for term in terms):
                    hits.append({"folder": folder["name"], "path": relative, "kind": "line", "line": number,
                                 "text": line.strip()[:SNIPPET], **mark})
                    if len(hits) >= limit:
                        return {"hits": hits, "truncated": True, "scanned_files": scanned}
        return {"hits": hits, "truncated": truncated, "scanned_files": scanned}

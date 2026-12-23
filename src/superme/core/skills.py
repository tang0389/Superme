"""Imported skill directories: SKILL.md header validation, bounded copies, listing."""

from __future__ import annotations

import functools
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import threading
from uuid import uuid4
import zipfile

import httpx2
import yaml
from sqlalchemy import delete, select, update

from . import icons, onboarding, safe_yaml
from .errors import HubError, validation_error
from .library import _lines
from .mcp_manager import conflict
from .registry import _id, _now, _version
from .store import resources, skills

MAX_SKILL_MD = 262144
MAX_FILES = 2000
MAX_BYTES = 64 * 1024 * 1024
MAX_FRONTMATTER = 16384
MAX_HEADER = 65536  # characters of the header as written
READ_MAX = 2 * 1024 * 1024  # skill_read: one file
MAX_BATCH = 200  # folder import
_NOT_SKILLS = {"node_modules", "__pycache__"}
# "owner/repo" or a github.com address, optionally /tree/<ref>/<folder>, is downloaded into
# <data>/skill-sources/ and imported from there; nothing is installed into any agent.
_GITHUB_SOURCE = re.compile(r"(?:https?://github\.com/)?([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9_.-]{1,100}?)(?:\.git)?(?:/tree/([^/\s]+)(?:/(\S*?))?)?/?")
MAX_ARCHIVE = 64 * 1024 * 1024
_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_FRONTMATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)
_SKILL_COLUMNS = ("skill_name", "source_path", "frontmatter", "file_count", "byte_count", "imported_at")


def invalid() -> HubError:
    return HubError("skill_invalid", "SKILL.md is missing or its header is invalid.", 422)


def path_not_found() -> HubError:
    return HubError("path_not_found", "Path is not an existing directory.", 422)


def download_failed() -> HubError:
    return HubError("skill_download_failed", "The repository could not be downloaded from GitHub.", 502)


def too_large() -> HubError:
    return HubError("skill_too_large", "Skill directory exceeds the size limits.", 422)


def skill_dto(resource: dict, skill: dict) -> dict:
    return dict(resource, status="ready" if resource["enabled"] else "stopped", icon=skill.get("icon"), collection=skill.get("collection"),
                origin=skill.get("origin"), commit=skill.get("commit"),
                **{key: skill[key] for key in _SKILL_COLUMNS})


def parse_header(text: str) -> dict:
    """The Agent Skills frontmatter: name and description are required and bounded."""
    match = _FRONTMATTER.match(text)
    if match is None:
        raise invalid()
    try:
        header = safe_yaml.load(match.group(1), MAX_HEADER)
    except yaml.YAMLError:
        raise invalid() from None
    if not isinstance(header, dict):
        raise invalid()
    name, description = header.get("name"), header.get("description")
    if not isinstance(name, str) or len(name) > 64 or _NAME.fullmatch(name) is None:
        raise invalid()
    if not isinstance(description, str) or not description.strip() or len(description) > 1024:
        raise invalid()
    try:
        header = json.loads(json.dumps(header, default=str, ensure_ascii=False))
    except (TypeError, ValueError, RecursionError):
        raise invalid() from None
    if len(json.dumps(header, ensure_ascii=False).encode("utf-8")) > MAX_FRONTMATTER:
        header = {"name": name, "description": description}
    return header


def source_directory(value) -> Path:
    if not isinstance(value, str) or "\x00" in value or not value.strip() or len(value) > 4096:
        raise validation_error()
    path = Path(value.strip()).expanduser()
    if not path.is_absolute():
        raise path_not_found()
    path = Path(os.path.normpath(path))
    if not path.is_dir():
        raise path_not_found()
    return path


def read_header(source: Path) -> tuple[str, dict, str]:
    """Validate SKILL.md of a skill directory. The copy is named after the header (
    a folder such as `my-skill-folder` holding `name: my-skill` is accepted)."""
    skill_md = source / "SKILL.md"
    try:
        if not skill_md.is_file():
            raise invalid()
        if skill_md.stat().st_size > MAX_SKILL_MD:
            raise too_large()
        text = skill_md.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise invalid() from None
    header = parse_header(text)
    return header["name"], header, text


def scan(source: Path) -> tuple[list[Path], int]:
    """Regular files below source, following symlinks once per directory, within the caps."""
    files: list[Path] = []
    total = 0
    seen: set[Path] = set()
    for root, directories, names in os.walk(source, followlinks=True):
        kept = []
        for directory in directories:
            try:
                real = (Path(root) / directory).resolve()
            except OSError:
                continue
            if real not in seen:
                seen.add(real)
                kept.append(directory)
        directories[:] = kept
        for name in names:
            path = Path(root) / name
            try:
                if not path.is_file():
                    continue
                total += path.stat().st_size
            except OSError:
                continue
            files.append(path)
            if len(files) > MAX_FILES or total > MAX_BYTES:
                raise too_large()
    return files, total


def copy_files(source: Path, files: list[Path], destination: Path) -> None:
    for path in files:
        target = destination / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)


def _refreshes(method):
    """After every skill change (even a failed or partial one) the clients folder follows the database."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        finally:
            self.refresh_clients()
    return wrapper


class SkillManager:
    """Synchronous operations; callers run them off the event loop."""

    def __init__(self, runtime):
        self.runtime = runtime
        # Commit plus directory swap is short; serializing it keeps two overlapping
        # reimports (or a reimport and a delete) from interleaving their renames. the clients
        # folder is rewritten under the same lock, so it never copies a copy in mid-swap.
        self._swap = threading.Lock()

    @property
    def store(self):
        if not self.runtime.started or self.runtime._store is None:
            raise HubError("not_ready", "Backend is not ready.", 503)
        return self.runtime._store

    def _directory(self, resource_id: str, suffix: str = "") -> Path:
        return self.runtime.paths.data / "skills" / (resource_id + suffix)

    def clients_folder(self) -> Path:
        """<data_dir>/clients, absolute, as exports and snippets name it."""
        return self.runtime.paths.data.resolve() / "clients"

    def refresh_clients(self) -> None:
        """Rewrite the clients folder from the enabled skills. Never raises: the skill change itself already
        succeeded, and the next change or start writes it again."""
        try:
            with self._swap:
                onboarding.write_clients(self.clients_folder(), self.enabled_copies())
        except Exception as exc:
            try:
                self.runtime.log("clients_refresh_failed", error_type=type(exc).__name__)
            except Exception:  # an unwritable log must not undo the skill change or stop the start
                pass

    def enabled_copies(self) -> list[tuple[str, Path]]:
        """(skill name, copy directory) for every enabled skill; used by the onboarding exports."""
        return [(item["skill_name"], self._directory(item["id"]) / item["skill_name"])
                for item in self.list() if item["enabled"]]

    def _current(self, connection, resource_id: str) -> tuple[dict, dict]:
        resource = connection.execute(select(resources).where(resources.c.id == resource_id)).mappings().first()
        skill = connection.execute(select(skills).where(skills.c.resource_id == resource_id)).mappings().first()
        if resource is None or skill is None:
            raise HubError("not_found", "Skill was not found.", 404)
        return dict(resource), dict(skill)

    def get(self, resource_id: str) -> dict:
        resource_id = _id(resource_id)
        with self.store.transaction() as connection:
            return skill_dto(*self._current(connection, resource_id))

    def list(self) -> list[dict]:
        with self.store.transaction() as connection:
            ids = connection.execute(select(resources.c.id).join(skills)
                                     .order_by(resources.c.created_at, resources.c.id)).scalars()
            return [skill_dto(*self._current(connection, resource_id)) for resource_id in ids]

    def _taken(self, connection, name: str, exclude: str | None = None) -> bool:
        query = select(skills.c.resource_id).where(skills.c.skill_name == name)
        if exclude is not None:
            query = query.where(skills.c.resource_id != exclude)
        return connection.execute(query).first() is not None

    def _stage(self, source: Path, directory: Path) -> tuple[str, dict, int, int]:
        """Validate and copy a skill directory into `directory`; nothing is written on failure."""
        name, header, _ = read_header(source)
        files, total = scan(source)
        shutil.rmtree(directory, ignore_errors=True)
        try:
            copy_files(source, files, directory / name)
        except OSError:
            shutil.rmtree(directory, ignore_errors=True)
            raise HubError("skill_copy_failed", "Skill files could not be copied.", 500) from None
        return name, header, len(files), total

    def _repository(self, owner: str, repo: str) -> Path:
        return self.runtime.paths.data / "skill-sources" / f"{owner}_{repo}".lower()  # an owner has no "_"

    def _download(self, owner: str, repo: str, ref: str | None, folder: str | None) -> tuple[Path, str | None]:
        """Fetch a GitHub repository archive into <data>/skill-sources/<owner>_<repo>, replacing an earlier download."""
        if folder and any(part in {"", ".", ".."} for part in folder.split("/")):
            raise validation_error()
        target = self._repository(owner, repo)
        staging = target.with_name(f"{target.name}.new-{uuid4().hex}")
        staging.mkdir(parents=True)
        try:
            buffer = io.BytesIO()
            with httpx2.Client(timeout=60, follow_redirects=True, max_redirects=5) as client:
                with client.stream("GET", f"https://github.com/{owner}/{repo}/archive/{ref or 'HEAD'}.zip") as response:
                    if response.status_code != 200:
                        raise download_failed()
                    for chunk in response.iter_bytes():
                        buffer.write(chunk)
                        if buffer.tell() > MAX_ARCHIVE:
                            raise too_large()
            with zipfile.ZipFile(buffer) as archive:
                comment = archive.comment.decode("ascii", "replace").strip()  # GitHub writes the commit id there (git archive)
                commit = comment.lower() if re.fullmatch(r"[0-9a-fA-F]{40}", comment) else None
                members = [member for member in archive.infolist() if not member.is_dir()]
                if len(members) > 5 * MAX_FILES or sum(member.file_size for member in members) > 4 * MAX_BYTES:
                    raise too_large()
                for member in members:
                    parts = PurePosixPath(member.filename).parts[1:]  # GitHub wraps everything in <repo>-<ref>/
                    if not parts or any(part in {"", ".", ".."} for part in parts) or (member.external_attr >> 16) & 0o170000 == 0o120000:
                        continue  # no escapes, no links
                    destination = staging.joinpath(*parts)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(member) as source, open(destination, "wb") as copy:
                        shutil.copyfileobj(source, copy)
        except HubError:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise download_failed() from None
        previous = target.with_name(f"{target.name}.old-{uuid4().hex}")
        with self._swap:
            if target.exists():
                os.rename(target, previous)
            os.rename(staging, target)
        shutil.rmtree(previous, ignore_errors=True)
        return (target.joinpath(*folder.split("/")) if folder else target), commit

    def _place(self, skill) -> Path:
        """The folder a skill is read from. One from GitHub is in its repository's download; up to 0.34 that was
        <owner>-<repo>, which two repositories could share."""
        place, downloads = Path(skill["source_path"]), self.runtime.paths.data / "skill-sources"
        match = _GITHUB_SOURCE.fullmatch(skill["origin"] or "")
        if match is None or downloads not in place.parents:
            return place
        return self._repository(*match.group(1, 2)).joinpath(*place.relative_to(downloads).parts[1:])

    def _same_source(self, folder: Path) -> dict | None:
        with self.store.transaction() as connection:
            rows = connection.execute(select(resources.c.id, resources.c.version, skills.c.source_path, skills.c.origin).join(skills)).mappings()
            return next(({"id": row["id"], "version": row["version"]} for row in rows if self._place(row) == folder), None)

    @_refreshes
    def create(self, path) -> dict:
        """A folder holding a SKILL.md is one skill; any other folder imports every skill
        found inside it (at most four levels down, hidden folders skipped), updates the ones already imported
        from the same place, and reports the ones it skipped. A GitHub address is downloaded first."""
        text = path.strip() if isinstance(path, str) else ""
        match = _GITHUB_SOURCE.fullmatch(text) if not text.startswith(("/", "~", ".")) else None
        origin = commit = None
        if match:
            downloaded, commit = self._download(*match.groups())
            path = str(downloaded)
            owner, repo, ref, folder = match.groups()
            origin = f"{owner}/{repo}" + (f"/tree/{ref}" + (f"/{folder}" if folder else "") if ref else "")
        source = source_directory(path)
        collection = f"{match.group(1)}/{match.group(2)}" if match else source.name  # one group in the list per batch
        if (source / "SKILL.md").exists():
            try:
                return self._create_one(source, origin=origin, commit=commit)
            except HubError as exc:  # importing the same place again updates it, as the form says
                existing = self._same_source(source) if exc.code == "skill_exists" else None
                if existing is None:
                    raise
                return self._reimport(existing["id"], existing["version"], origin=origin, commit=commit)
        found: list[Path] = []
        for current, directories, names in os.walk(source):
            if "SKILL.md" in names:
                found.append(Path(current))
                directories[:] = []  # skills do not nest
                continue
            depth = len(Path(current).relative_to(source).parts)
            directories[:] = sorted(name for name in directories if not name.startswith(".") and name not in _NOT_SKILLS) if depth < 4 else []
            if len(found) >= MAX_BATCH:
                break
        if not found:
            raise invalid()
        items, updated, skipped = [], [], []
        for folder in found[:MAX_BATCH]:
            try:
                try:
                    items.append(self._create_one(folder, collection, origin, commit))
                except HubError as exc:
                    existing = self._same_source(folder) if exc.code == "skill_exists" else None
                    if existing is None:
                        raise
                    updated.append(self._reimport(existing["id"], existing["version"], collection, origin, commit))  # imported from here before: refresh it
            except HubError as exc:
                skipped.append({"path": folder.relative_to(source).as_posix(), "code": exc.code, "message": exc.message})
        return {"items": items, "updated": updated, "skipped": skipped}

    def _create_one(self, source: Path, collection: str | None = None, origin: str | None = None, commit: str | None = None,
                    enabled: bool = True) -> dict:
        name, header, _ = read_header(source)
        with self.store.transaction() as connection:
            if self._taken(connection, name):
                raise HubError("skill_exists", "A skill with this name already exists.", 409)
        resource_id = str(uuid4())
        directory = self._directory(resource_id)
        name, header, count, total = self._stage(source, directory)
        now = _now()
        resource = {"id": resource_id, "type": "skill", "name": name, "description": header["description"][:500],
                    "enabled": enabled, "capabilities": [], "credential_ref": None, "version": 1,
                    "status": "unconfigured", "created_at": now, "updated_at": now}
        icon = icons.skill_icon(source, name)
        skill = {"resource_id": resource_id, "skill_name": name, "source_path": str(source), "frontmatter": header, "icon": icon, "collection": collection,
                 "origin": origin, "commit": commit, "file_count": count, "byte_count": total, "imported_at": now}
        try:
            with self.store.transaction(write=True) as connection:
                if self._taken(connection, name):
                    raise HubError("skill_exists", "A skill with this name already exists.", 409)
                connection.execute(resources.insert().values(**resource))
                connection.execute(skills.insert().values(**skill))
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        return skill_dto(resource, skill)

    @_refreshes
    def restored(self, source: Path, record: dict) -> dict:
        """A skill from a backup's files, keeping where it was first imported from and whether it was on."""
        text = lambda key: record.get(key) if isinstance(record.get(key), str) else None  # noqa: E731
        item = self._create_one(source, text("collection"), text("origin"), text("commit"), record.get("enabled") is True)
        with self.store.transaction(write=True) as connection:
            connection.execute(update(skills).where(skills.c.resource_id == item["id"]).values(source_path=text("source") or str(source)))
        return self.get(item["id"])

    @_refreshes
    def reimport(self, resource_id: str, expected_version: int) -> dict:
        """Reimport: a local folder is read again; a skill from GitHub is pulled again first."""
        with self.store.transaction() as connection:
            _, skill = self._current(connection, _id(resource_id))
        commit = None
        if skill.get("origin") and (match := _GITHUB_SOURCE.fullmatch(skill["origin"])):
            _, commit = self._download(*match.groups())
        return self._reimport(resource_id, expected_version, commit=commit)

    def _reimport(self, resource_id: str, expected_version: int, collection: str | None = None, origin: str | None = None,
                  commit: str | None = None) -> dict:
        """Without the folder refresh: a batch import (create) refreshes once at its end."""
        _version(expected_version)
        resource_id = _id(resource_id)
        with self.store.transaction() as connection:
            resource, skill = self._current(connection, resource_id)
        if resource["version"] != expected_version:
            raise conflict()
        source = source_directory(str(self._place(skill)))
        name, header, _ = read_header(source)
        if name != skill["skill_name"]:
            raise invalid()
        # Every attempt stages into its own directory, so a losing attempt only ever removes its own files.
        attempt = uuid4().hex
        staging, previous = self._directory(resource_id, ".new-" + attempt), self._directory(resource_id, ".old-" + attempt)
        name, header, count, total = self._stage(source, staging)
        changes = {"source_path": str(source), "frontmatter": header, "file_count": count, "byte_count": total, "imported_at": _now(), "icon": icons.skill_icon(source, name),
                   **({"collection": collection} if collection else {}), **({"origin": origin} if origin else {}), **({"commit": commit} if commit else {})}
        try:
            with self._swap:
                with self.store.transaction(write=True) as connection:
                    row = connection.execute(update(resources).where(resources.c.id == resource_id, resources.c.version == expected_version)
                                             .values(description=header["description"][:500], version=resources.c.version + 1,
                                                     updated_at=_now()).returning(*resources.c)).mappings().first()
                    if row is None:
                        raise conflict()
                    connection.execute(update(skills).where(skills.c.resource_id == resource_id).values(**changes))
                current = self._directory(resource_id)
                if current.exists():
                    os.rename(current, previous)
                os.rename(staging, current)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        shutil.rmtree(previous, ignore_errors=True)
        return skill_dto(dict(row), dict(skill, **changes))

    @_refreshes
    def set_enabled(self, resource_id: str, expected_version: int, enabled: bool) -> dict:
        _version(expected_version)
        resource_id = _id(resource_id)
        if type(enabled) is not bool:
            raise validation_error()
        with self.store.transaction(write=True) as connection:
            resource, skill = self._current(connection, resource_id)
            row = connection.execute(update(resources).where(resources.c.id == resource_id, resources.c.version == expected_version)
                                     .values(enabled=enabled, version=resources.c.version + 1, updated_at=_now())
                                     .returning(*resources.c)).mappings().first()
            if row is None:
                raise conflict()
            return skill_dto(dict(row), skill)

    @_refreshes
    def delete(self, resource_id: str, expected_version: int) -> None:
        _version(expected_version)
        resource_id = _id(resource_id)
        with self.store.transaction(write=True) as connection:
            resource, _ = self._current(connection, resource_id)
            if resource["version"] != expected_version:
                raise conflict()
            connection.execute(delete(resources).where(resources.c.id == resource_id))
        with self._swap:
            for path in self._directory(resource_id).parent.glob(resource_id + "*"):
                shutil.rmtree(path, ignore_errors=True)

    def content(self, resource_id: str) -> dict:
        skill = self.get(resource_id)
        try:
            text = (self._directory(skill["id"]) / skill["skill_name"] / "SKILL.md").read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            raise HubError("not_found", "Skill files were not found.", 404) from None
        return {"skill_md": text}

    # ----- gateway tools: skill_list / skill_read over the enabled copies (read-only, nothing is run) -----

    def tool_list(self) -> dict:
        return {"skills": [{"name": item["skill_name"], "description": item["frontmatter"].get("description", "")}
                           for item in self.list() if item["enabled"]]}

    def tool_read(self, name, path=None, start_line=None) -> dict:
        if not isinstance(name, str) or not (path is None or isinstance(path, str)):
            raise validation_error()
        item = next((item for item in self.list() if item["enabled"] and item["skill_name"] == name), None)
        if item is None:
            raise HubError("not_found", "Skill was not found.", 404)
        root = (self._directory(item["id"]) / name).resolve()
        target = (root / (path or "SKILL.md")).resolve()
        if root not in target.parents or not target.is_file():
            raise HubError("not_found", "Skill file was not found.", 404)
        try:
            if target.stat().st_size > READ_MAX:
                raise ValueError
            text = target.read_text(encoding="utf-8")
        except (OSError, ValueError):  # UnicodeDecodeError is a ValueError
            raise HubError("skill_file_unreadable", "Skill file is not UTF-8 text of at most 2 MiB.", 422) from None
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if len(lines) > 1 and lines[-1] == "":
            lines.pop()
        if start_line is not None and (type(start_line) is not int or not 1 <= start_line <= len(lines)):
            raise validation_error()
        start = (start_line or 1) - 1
        body, end, cut = _lines(lines, start, len(lines))
        relative = target.relative_to(root).as_posix()
        result = {"name": name, "path": relative, "total_lines": len(lines), "start_line": start + 1, "end_line": end,
                  "text": body, "next_start_line": end + 1 if end < len(lines) else None, **({"truncated": True} if cut else {})}
        if relative == "SKILL.md":
            # Where the skill's copy is on this computer, so an agent that can run
            # commands runs the skill's scripts from there; the path stays the same across re-imports.
            result["directory"] = str(root)
            result["files"] = sorted(file.relative_to(root).as_posix() for file in root.rglob("*")
                                     if file.is_file() and file != target)[:MAX_FILES]
        return result

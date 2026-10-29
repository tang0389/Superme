"""Imported skill directories: SKILL.md header validation, bounded copies, listing."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import threading
from uuid import uuid4

import yaml
from sqlalchemy import delete, select, update

from .errors import HubError, validation_error
from .mcp_manager import conflict
from .registry import _id, _now, _version
from .store import resources, skills

MAX_SKILL_MD = 262144
MAX_FILES = 2000
MAX_BYTES = 64 * 1024 * 1024
MAX_FRONTMATTER = 16384
_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_FRONTMATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)
_SKILL_COLUMNS = ("skill_name", "source_path", "frontmatter", "file_count", "byte_count", "imported_at")


def invalid() -> HubError:
    return HubError("skill_invalid", "SKILL.md is missing or its header is invalid.", 422)


def path_not_found() -> HubError:
    return HubError("path_not_found", "Path is not an existing directory.", 422)


def too_large() -> HubError:
    return HubError("skill_too_large", "Skill directory exceeds the size limits.", 422)


def skill_dto(resource: dict, skill: dict) -> dict:
    return dict(resource, status="ready" if resource["enabled"] else "stopped",
                **{key: skill[key] for key in _SKILL_COLUMNS})


def parse_header(text: str) -> dict:
    """The Agent Skills frontmatter: name and description are required and bounded."""
    match = _FRONTMATTER.match(text)
    if match is None:
        raise invalid()
    try:
        header = yaml.safe_load(match.group(1))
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
    except (TypeError, ValueError):
        raise invalid() from None
    if len(json.dumps(header, ensure_ascii=False).encode("utf-8")) > MAX_FRONTMATTER:
        header = {"name": name, "description": description}
    return header


def source_directory(value) -> Path:
    if not isinstance(value, str) or "\x00" in value or not value.strip() or len(value) > 4096:
        raise validation_error()
    path = Path(value)
    if not path.is_absolute():
        raise path_not_found()
    path = Path(os.path.normpath(path))
    if not path.is_dir():
        raise path_not_found()
    return path


def read_header(source: Path) -> tuple[str, dict, str]:
    """Validate SKILL.md of a skill directory; the name must equal the directory name."""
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
    if header["name"] != source.name:
        raise invalid()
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


class SkillManager:
    """Synchronous operations; callers run them off the event loop."""

    def __init__(self, runtime):
        self.runtime = runtime
        # Commit plus directory swap is short; serializing it keeps two overlapping
        # reimports (or a reimport and a delete) from interleaving their renames.
        self._swap = threading.Lock()

    @property
    def store(self):
        if not self.runtime.started or self.runtime._store is None:
            raise HubError("not_ready", "Backend is not ready.", 503)
        return self.runtime._store

    def _directory(self, resource_id: str, suffix: str = "") -> Path:
        return self.runtime.paths.data / "skills" / (resource_id + suffix)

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

    def create(self, path) -> dict:
        source = source_directory(path)
        name, header, _ = read_header(source)
        with self.store.transaction() as connection:
            if self._taken(connection, name):
                raise HubError("skill_exists", "A skill with this name already exists.", 409)
        resource_id = str(uuid4())
        directory = self._directory(resource_id)
        name, header, count, total = self._stage(source, directory)
        now = _now()
        resource = {"id": resource_id, "type": "skill", "name": name, "description": header["description"][:500],
                    "enabled": False, "capabilities": [], "credential_ref": None, "version": 1,
                    "status": "unconfigured", "created_at": now, "updated_at": now}
        skill = {"resource_id": resource_id, "skill_name": name, "source_path": str(source), "frontmatter": header,
                 "file_count": count, "byte_count": total, "imported_at": now}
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

    def reimport(self, resource_id: str, expected_version: int) -> dict:
        _version(expected_version)
        resource_id = _id(resource_id)
        with self.store.transaction() as connection:
            resource, skill = self._current(connection, resource_id)
        if resource["version"] != expected_version:
            raise conflict()
        source = source_directory(skill["source_path"])
        name, header, _ = read_header(source)
        if name != skill["skill_name"]:
            raise invalid()
        # Every attempt stages into its own directory, so a losing attempt only ever removes its own files.
        attempt = uuid4().hex
        staging, previous = self._directory(resource_id, ".new-" + attempt), self._directory(resource_id, ".old-" + attempt)
        name, header, count, total = self._stage(source, staging)
        changes = {"frontmatter": header, "file_count": count, "byte_count": total, "imported_at": _now()}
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

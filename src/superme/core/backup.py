"""One-file backups of the irreplaceable data and an offline restore that keeps what it replaces."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import sqlite3
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from .errors import HubError
from .locking import InstanceLock
from .paths import RuntimePaths
from .store import SCHEMA_VERSION

FORMAT, FORMAT_VERSION = "superme-backup", 1
DATABASE, SETTINGS, SKILLS = "state/superme.sqlite", "config/settings.yaml", "skills"
COUNTED = (("MCP servers", "SELECT COUNT(*) FROM resources WHERE type = 'mcp'"),
           ("API connections", "SELECT COUNT(*) FROM resources WHERE type = 'api'"),
           ("skills", "SELECT COUNT(*) FROM resources WHERE type = 'skill'"),
           ("tools", "SELECT COUNT(*) FROM resources WHERE type = 'tool'"),
           ("memories", "SELECT COUNT(*) FROM memory_entries"),
           ("memory entities", "SELECT COUNT(*) FROM memory_entities"),
           ("library folders", "SELECT COUNT(*) FROM library_folders"),
           ("credential references", "SELECT COUNT(*) FROM credentials"))


def stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def _snapshot(database: Path) -> bytes:
    """A consistent copy through SQLite's online backup, taken while other connections may write."""
    source = sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)  # as_uri escapes '#', '?' and '%' in the path
    target = sqlite3.connect(":memory:")
    try:
        source.backup(target)
        return target.serialize()
    finally:
        source.close()
        target.close()


def create(paths: RuntimePaths) -> bytes:
    """ZIP bytes: manifest.json plus the database snapshot, settings and imported skills. Never the token or logs."""
    paths.validate()
    files: dict[str, bytes] = {DATABASE: _snapshot(paths.database)}
    if paths.config.is_file():
        files[SETTINGS] = paths.config.read_bytes()
    skills = paths.data / SKILLS
    if skills.is_dir():
        for path in sorted(skills.rglob("*")):
            if path.is_file() and not path.is_symlink():
                files[path.relative_to(paths.data).as_posix()] = path.read_bytes()
    connection = sqlite3.connect(":memory:")
    try:
        connection.deserialize(files[DATABASE])
        schema = connection.execute("PRAGMA user_version").fetchone()[0]
    finally:
        connection.close()
    manifest = {"format": FORMAT, "format_version": FORMAT_VERSION, "schema_version": schema,
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
                "files": [{"path": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                          for name, data in sorted(files.items())]}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, indent=2))
        for name, data in sorted(files.items()):
            archive.writestr(name, data)
    return buffer.getvalue()


class RestoreError(Exception):
    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


def _allowed(name: str) -> bool:
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or "\\" in name or not path.parts:
        return False
    return name in (DATABASE, SETTINGS) or (path.parts[0] == SKILLS and len(path.parts) > 1)


def _read(archive_path: Path) -> tuple[dict, dict[str, bytes]]:
    try:
        with zipfile.ZipFile(archive_path) as archive:
            entries = [info for info in archive.infolist() if not info.is_dir()]
            if any((info.external_attr >> 16) & 0o170000 == 0o120000 for info in entries):
                raise RestoreError("The backup contains a symbolic link.")
            manifest = json.loads(archive.read("manifest.json"))
            files = {info.filename: archive.read(info) for info in entries if info.filename != "manifest.json"}
    except RestoreError:
        raise
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        raise RestoreError("The file is not a readable Superme backup.") from None
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT or manifest.get("format_version") != FORMAT_VERSION:
        raise RestoreError("Unknown backup format.")
    schema = manifest.get("schema_version")
    if type(schema) is not int or schema > SCHEMA_VERSION:
        raise RestoreError("The backup comes from a newer Superme; update Superme first.")
    listed = manifest.get("files")
    if not isinstance(listed, list) or not all(isinstance(item, dict) for item in listed):
        raise RestoreError("The backup manifest is damaged.")
    names = [item.get("path") for item in listed]
    if len(set(names)) != len(names) or set(names) != set(files) or DATABASE not in files:
        raise RestoreError("The backup files do not match its manifest.")
    for item in listed:
        name = item["path"]
        if not isinstance(name, str) or not _allowed(name):
            raise RestoreError("The backup contains a path outside the data directory.")
        if item.get("size") != len(files[name]) or item.get("sha256") != hashlib.sha256(files[name]).hexdigest():
            raise RestoreError("A file in the backup is damaged (size or checksum mismatch).")
    connection = sqlite3.connect(":memory:")
    try:
        connection.deserialize(files[DATABASE])
        actual = connection.execute("PRAGMA user_version").fetchone()[0]
    except sqlite3.Error:
        raise RestoreError("The database in the backup cannot be opened.") from None
    finally:
        connection.close()
    if actual != schema:
        raise RestoreError("The backup manifest does not match its database.")
    return manifest, files


def _counts(database: bytes) -> list[str]:
    connection = sqlite3.connect(":memory:")
    try:
        connection.deserialize(database)
        lines = []
        for label, query in COUNTED:
            try:
                lines.append(f"{connection.execute(query).fetchone()[0]} {label}")
            except sqlite3.Error:
                pass
        return lines
    finally:
        connection.close()


def restore(data_dir: Path, archive_path: Path) -> str:
    """Replace the data with the backup while no backend runs; the replaced files move to backups/pre-restore-*."""
    paths = RuntimePaths.from_data_dir(data_dir)
    try:
        paths.prepare()  # a fresh data directory is a valid restore target
    except HubError:
        raise RestoreError("The data directory cannot be used.") from None
    lock = InstanceLock(paths)
    try:
        lock.acquire()
    except HubError as exc:
        if exc.code == "instance_locked":
            raise RestoreError("Superme is running on this data directory; stop it first.", 2) from None
        raise RestoreError("The data directory could not be locked.") from None
    try:
        _, files = _read(archive_path)
        aside = paths.data / "backups" / f"pre-restore-{stamp()}"
        for number in range(2, 1000):  # never reuse the folder of an earlier restore in the same second
            if not aside.exists():
                break
            aside = aside.with_name(f"pre-restore-{stamp()}-{number}")
        skills = paths.data / SKILLS
        skills_existed = skills.exists()
        # P11: the vectors are not in backups; moving them aside makes the restored entries pending again.
        current = [paths.database, *(Path(str(paths.database) + suffix) for suffix in ("-wal", "-shm", "-journal")), paths.config, skills,
                   paths.data / "memory" / "qdrant"]
        moved: list[tuple[Path, Path]] = []
        written: list[Path] = []
        try:
            for path in current:
                if path.exists():
                    target = aside / path.relative_to(paths.data)
                    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    os.rename(path, target)
                    moved.append((path, target))
            for name, data in files.items():
                target = paths.data / name
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                temporary = target.with_name(target.name + ".restoring")
                written.append(temporary)
                descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
                with os.fdopen(descriptor, "wb") as handle:
                    handle.write(data)
                os.replace(temporary, target)
                written.append(target)
        except OSError:
            # Undo only what this restore created; anything not yet moved aside is still the user's original.
            for path in written:
                path.unlink(missing_ok=True)
            if not skills_existed or any(original == skills for original, _ in moved):
                shutil.rmtree(skills, ignore_errors=True)
            try:
                for original, target in reversed(moved):
                    os.rename(target, original)
            except OSError:
                raise RestoreError(f"Restore failed and the original data could not be moved back; it is in {aside}.") from None
            raise RestoreError("Restore failed; the original data was put back.") from None
    finally:
        lock.close()
    kept = f" The replaced data is kept in {aside}." if moved else ""
    return (f"Restored {', '.join(_counts(files[DATABASE]))}.{kept} "
            "Credential values stay in the macOS Keychain and are not part of backups.")

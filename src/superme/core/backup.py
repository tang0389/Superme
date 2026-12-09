"""One-file backups of memory and Library, a resource checklist for the user, and an offline restore that keeps what it replaces."""

from __future__ import annotations

import hashlib
import html
import io
import json
import os
import re
import shutil
import sqlite3
import zipfile
from contextlib import suppress
from datetime import date, datetime, timezone
from pathlib import Path, PurePosixPath
from uuid import uuid4

from . import icons
from .errors import HubError
from .locking import InstanceLock
from .paths import RuntimePaths
from .store import SCHEMA_VERSION

FORMAT, FORMAT_VERSION = "superme-backup", 1
DAILY, KEEP = re.compile(r"superme\.sqlite\.bak\.(\d{8})(\.partial)?"), 7  # P18b's whole-database copies, removed since P18d
DAILY_ZIP = re.compile(r"superme-backup-(\d{8})\.zip(\.partial)?")  # P18d: one backup per local day, the newest KEEP kept
# P18d (user 2026-11-14): a backup holds memory and Library only; resources and clients stay out (their settings are private).
KEPT = ("memory_entries", "memory_history", "memory_details", "memory_topics", "memory_topic_entries", "library_folders",
        "graph_nodes", "graph_papers", "graph_identifiers", "graph_relations", "graph_attachments", "graph_records",
        "graph_record_links", "graph_results", "graph_log", "wiki_pages", "wiki_history")  # P19: the graph; P21: its records and
# results, parents first; P24: the wiki
CHECKLIST, GROUPS = "resources.html", (("mcp", "MCP servers"), ("api", "API connections"), ("skill", "Skills"), ("tool", "Tools"))
PENDING, SQLITE, UPLOAD_LIMIT = "restore-pending", b"SQLite format 3\x00", 256 << 20  # P18c
CACHES = ("skill_downloads", "tool_caches", "old_logs", "cached_images")  # P18c: what Clear cache may remove (v0.30.1: images, user 2026-11-18)
DATABASE, SETTINGS, SKILLS = "state/superme.sqlite", "config/settings.yaml", "skills"
COUNTED = (("memories", "SELECT COUNT(*) FROM memory_entries"), ("memory topics", "SELECT COUNT(*) FROM memory_topics"),
           ("library folders", "SELECT COUNT(*) FROM library_folders"), ("wiki pages", "SELECT COUNT(*) FROM wiki_pages"))


def stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def _copy(database: Path, target: sqlite3.Connection) -> None:
    """A consistent copy through SQLite's online backup, taken while other connections may write."""
    source = sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)  # as_uri escapes '#', '?' and '%' in the path
    try:
        source.backup(target)
    finally:
        source.close()


def _checklist(connection: sqlite3.Connection) -> str:
    """P18d: the resources as a bookmarks-like page for the user. Names only; a set of skills imported together shows as its repository
    or folder, an API connection lists its endpoints with their capability (user 2026-11-14). No address, path, header or secret."""
    rows = connection.execute('SELECT r.type, r.name, s.origin, s.collection, a.endpoints, s."commit" FROM resources r '
                              "LEFT JOIN skills s ON s.resource_id = r.id LEFT JOIN api_connections a ON a.resource_id = r.id "
                              "ORDER BY r.type, lower(r.name)").fetchall()
    escape = html.escape

    def item(name: str, link: str | None = None, extra: str = "", inner: str = "") -> str:
        text = f'<a href="{escape(link)}">{escape(name)}</a>' if link else escape(name)
        return f"<li>{text}{escape(extra)}{inner}</li>"

    def entries(kind: str) -> list[str]:
        mine = [row for row in rows if row[0] == kind]
        if kind == "api":
            out = []
            for _, name, _, _, endpoints, _ in mine:
                listed = json.loads(endpoints) if isinstance(endpoints, str) else endpoints or []
                inner = "".join(item(point.get("name", ""), extra=f" · {point['capability']}" if point.get("capability") else "")
                                for point in listed if isinstance(point, dict))
                out.append(item(name, inner=f"<ul>{inner}</ul>" if inner else ""))
            return out
        if kind != "skill":
            return [item(name) for _, name, *_ in mine]
        def pinned(address: str, commit: str | None) -> str:  # owner/repo[/tree/ref/folder] at the imported commit
            parts = address.split("/")
            folder = "/".join(parts[4:]) if len(parts) > 4 and parts[2] == "tree" else ""
            return f"https://github.com/{parts[0]}/{parts[1]}" + (f"/tree/{commit}" + (f"/{folder}" if folder else "") if commit else "")

        def at(commits) -> str:  # the imported commit, as in the user's request (2026-11-14)
            return " @ " + ", ".join(sorted(commit[:7] for commit in commits)) if commits else ""

        sets: dict[str, list] = {}
        out = []
        for _, name, origin, collection, _, commit in mine:
            if collection:
                sets.setdefault(collection, []).append(commit)
            else:
                out.append(item(name, pinned(origin, commit) if origin else None, at({commit} - {None})))
        for collection, commits in sorted(sets.items(), key=lambda pair: pair[0].lower()):
            github, known = "/" in collection, set(commits) - {None}  # a batch from GitHub records owner/repo; a local one its folder
            link = pinned(collection, next(iter(known)) if len(known) == 1 else None) if github else None
            out.append(item(collection, link, f"{at(known)} · {len(commits)} skill{'s' if len(commits) > 1 else ''}"))
        return out

    when = datetime.now().strftime("%Y-%m-%d %H:%M")
    parts = ["<!DOCTYPE html>", '<meta charset="utf-8">', f"<title>Superme resources {when}</title>",
             f"<h1>Superme resources · {when}</h1>", "<p>Not restored with this backup. Add the ones you need again in Superme.</p>"]
    for kind, label in GROUPS:
        listed = entries(kind)
        parts += [f"<h2>{label}</h2>", "<ul>" + "".join(listed) + "</ul>" if listed else "<p>None</p>"]
    return "\n".join(parts) + "\n"


def _reduced(database: Path) -> tuple[bytes, str]:
    """P18d: a snapshot whose only rows are memory and Library (every other table emptied, then vacuumed so nothing
    deleted stays in the file), and the checklist of the resources left out."""
    target = sqlite3.connect(":memory:")
    try:
        _copy(database, target)
        checklist = _checklist(target)
        names = [row[0] for row in target.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                                  "AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'memory_fts%'")]
        for name in names:
            if name not in KEPT:
                target.execute(f'DELETE FROM "{name}"')
        target.execute("INSERT INTO memory_fts(memory_fts) VALUES ('rebuild')")  # no words of deleted entries stay in the index
        target.commit()
        target.execute("VACUUM")
        return target.serialize(), checklist
    finally:
        target.close()


def daily(paths: RuntimePaths, today: date | None = None) -> None:
    """P18b/P18d: today's backup ZIP in backups/daily; only the newest KEEP stay; P18b's whole-database copies are removed."""
    folder, day = paths.data / "backups" / "daily", (today or date.today()).strftime("%Y%m%d")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = folder / f"superme-backup-{day}.zip"
    if not target.exists():
        partial = target.with_name(target.name + ".partial")
        try:
            descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(create(paths))
            os.replace(partial, target)
        finally:
            partial.unlink(missing_ok=True)
    found = [(match, path) for path in folder.iterdir() if (match := DAILY_ZIP.fullmatch(path.name))]
    for match, path in found:
        if match[2]:
            path.unlink(missing_ok=True)  # a backup cut short earlier
    for _, path in sorted((match[1], path) for match, path in found if not match[2])[:-KEEP]:
        path.unlink(missing_ok=True)
    for path in paths.database.parent.iterdir():
        if DAILY.fullmatch(path.name):
            path.unlink(missing_ok=True)


def create(paths: RuntimePaths) -> bytes:
    """ZIP bytes: manifest.json, the memory and Library database and resources.html (for the user; a restore never reads it)."""
    paths.validate()
    database, checklist = _reduced(paths.database)
    files: dict[str, bytes] = {DATABASE: database, CHECKLIST: checklist.encode("utf-8")}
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
    return name in (DATABASE, SETTINGS, CHECKLIST) or (path.parts[0] == SKILLS and len(path.parts) > 1)  # older ZIPs carry settings and skills


def _read(archive_path) -> tuple[dict, dict[str, bytes]]:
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


def _read_copy(data: bytes) -> dict[str, bytes]:
    """P18b: a daily copy is a bare Superme database; nothing newer than this code."""
    connection = sqlite3.connect(":memory:")
    try:
        connection.deserialize(data)
        schema = connection.execute("PRAGMA user_version").fetchone()[0]
        connection.execute("SELECT COUNT(*) FROM resources").fetchone()
    except sqlite3.Error:
        raise RestoreError("The file is not a readable Superme backup.") from None
    finally:
        connection.close()
    if schema > SCHEMA_VERSION:
        raise RestoreError("The backup comes from a newer Superme; update Superme first.")
    return {DATABASE: data}


def _files(data: bytes) -> dict[str, bytes]:
    """The files a backup restores: a bare daily copy (P18b) or a P9 ZIP, checked the same way."""
    return _read_copy(data) if data[:16] == SQLITE else _read(io.BytesIO(data))[1]


def copies(paths: RuntimePaths) -> list[dict]:
    """P18c/P18d: the daily backups, newest first."""
    folder = paths.data / "backups" / "daily"
    found = sorted(((match[1], path) for path in (folder.iterdir() if folder.is_dir() else ())
                    if (match := DAILY_ZIP.fullmatch(path.name)) and not match[2]), reverse=True)
    return [{"name": path.name, "date": f"{day[:4]}-{day[4:6]}-{day[6:]}", "size": path.stat().st_size} for day, path in found]


def upload_path(paths: RuntimePaths) -> tuple[Path, int]:
    """P18c: a new private file for an upload; concurrent requests never share one."""
    path = paths.data / f"{PENDING}.{uuid4().hex}.partial"
    return path, os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)


def stage(paths: RuntimePaths, *, copy: str | None = None, upload: Path | None = None) -> None:
    """P18c: a daily copy or an uploaded file, checked like --restore, kept as restore-pending for the next start.
    Read from the file, never copied whole in memory, so a large backup does not hold the interpreter for long."""
    source = upload
    if copy is not None:
        match, source = DAILY_ZIP.fullmatch(copy), paths.data / "backups" / "daily" / copy
        if not match or match[2] or not source.is_file():
            raise HubError("not_found", "Backup copy not found.", 404)
    try:
        with open(source, "rb") as handle:
            bare = handle.read(16) == SQLITE
        _read_copy(source.read_bytes()) if bare else _read(source)
    except OSError:
        raise HubError("invalid_backup", "The file is not a readable Superme backup.", 422) from None
    except RestoreError as exc:
        raise HubError("invalid_backup", str(exc), 422) from None
    target = paths.data / PENDING
    if upload is not None:
        os.replace(upload, target)
        return
    temporary, descriptor = upload_path(paths)
    os.close(descriptor)
    try:
        shutil.copyfile(source, temporary)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def apply_pending(data_dir: Path) -> str | None:
    """P18c: run by `python -m superme` before the backend starts; a refused restore keeps the data and drops the file."""
    pending = data_dir / PENDING
    if not pending.is_file():
        return None
    applying = pending.with_name(PENDING + ".applying")
    os.replace(pending, applying)  # applied at most once, whatever fails afterwards
    try:
        return restore(data_dir, applying)
    except RestoreError as exc:
        if exc.code == 2:  # another Superme holds the data directory: try again at the next start
            os.replace(applying, pending)
        raise
    finally:
        applying.unlink(missing_ok=True)


def _cache_paths(paths: RuntimePaths, key: str) -> list[Path]:
    if key == "skill_downloads":
        return [paths.data / "skill-sources"]
    if key == "tool_caches":
        return [tool / part for tool in sorted((paths.data / "tools").glob("*")) for part in ("tmp", "cache")]
    if key == "old_logs":
        return sorted(paths.log.parent.glob(paths.log.name + ".*"))
    return [paths.data / icons.CACHE]


def _size(path: Path) -> int:
    total = 0
    with suppress(OSError):
        if path.is_symlink() or not path.is_dir():
            return path.lstat().st_size if path.is_symlink() or path.exists() else 0
        for root, _, names in os.walk(path):  # never follows links
            for name in names:
                with suppress(OSError):
                    total += os.lstat(os.path.join(root, name)).st_size
    return total


def storage(paths: RuntimePaths) -> list[dict]:
    """P18c: the size of each clearable category, in bytes."""
    return [{"key": key, "size": sum(_size(path) for path in _cache_paths(paths, key))} for key in CACHES]


def clear(paths: RuntimePaths, keys: list[str]) -> list[dict]:
    """P18c: remove only the chosen categories; a file that cannot be removed is skipped."""
    if not keys or any(key not in CACHES for key in keys):
        raise HubError("validation_error", "Invalid resource fields.", 422)
    for key in dict.fromkeys(keys):
        for path in _cache_paths(paths, key):
            if path.is_symlink() or path.is_file():
                with suppress(OSError):
                    path.unlink()
            elif path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
    if "cached_images" in keys:
        icons.forget()
    return storage(paths)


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


def _transplant(paths: RuntimePaths, database: bytes) -> None:
    """P18d: bring the backup to this schema on a private copy, then replace only the memory and Library tables in one transaction."""
    from .store import SQLiteStore
    work = paths.data / f"{PENDING}.{uuid4().hex}.work"
    try:
        work_paths = RuntimePaths.from_data_dir(work)
        work_paths.prepare()
        work_paths.database.write_bytes(database)
        for target in (work_paths, paths):  # a fresh data directory gets its database here
            store = SQLiteStore(target)
            try:
                store.migrate()
            finally:
                store.close()
        connection = sqlite3.connect(paths.database, isolation_level=None)
        try:
            connection.execute("ATTACH DATABASE ? AS backup", (str(work_paths.database),))
            connection.execute("BEGIN IMMEDIATE")
            try:
                for table in reversed(KEPT):
                    connection.execute(f'DELETE FROM main."{table}"')
                for table in KEPT:
                    mine = {row[1] for row in connection.execute(f'PRAGMA main.table_info("{table}")')}
                    columns = ", ".join(f'"{row[1]}"' for row in connection.execute(f'PRAGMA backup.table_info("{table}")') if row[1] in mine)
                    connection.execute(f'INSERT INTO main."{table}" ({columns}) SELECT {columns} FROM backup."{table}"')
                connection.execute("INSERT INTO memory_fts(memory_fts) VALUES ('rebuild')")
                connection.execute("DELETE FROM memory_index_state")  # every restored entry is indexed again
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)


def restore(data_dir: Path, archive_path: Path) -> str:
    """P18d: replace memory and Library with the backup while no backend runs. Resources, clients, settings and skill files stay;
    the whole current database is kept in backups/pre-restore-* first."""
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
        try:
            data = archive_path.read_bytes()
        except OSError:
            raise RestoreError("The file is not a readable Superme backup.") from None
        files = _files(data)
        aside = paths.data / "backups" / f"pre-restore-{stamp()}"
        for number in range(2, 1000):  # never reuse the folder of an earlier restore in the same second
            if not aside.exists():
                break
            aside = aside.with_name(f"pre-restore-{stamp()}-{number}")
        qdrant, vectors = paths.data / "memory" / "qdrant", aside / "memory" / "qdrant"
        try:
            if paths.database.exists():
                (aside / "state").mkdir(mode=0o700, parents=True)
                copy = sqlite3.connect(aside / "state" / "superme.sqlite")
                try:
                    _copy(paths.database, copy)
                finally:
                    copy.close()
            if qdrant.exists():  # P11: the vectors are not in backups; the restored entries are indexed again
                vectors.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                os.rename(qdrant, vectors)
            _transplant(paths, files[DATABASE])
        except Exception:
            if vectors.exists() and not qdrant.exists():
                with suppress(OSError):
                    os.rename(vectors, qdrant)
            if not vectors.exists():  # nothing of the user's is only there: the current data was kept in place
                shutil.rmtree(aside, ignore_errors=True)
            raise RestoreError("Restore failed; the current data was kept.") from None
    finally:
        lock.close()
    kept = f" The data it replaced is kept in {aside}." if aside.exists() else ""
    return f"Restored {', '.join(_counts(files[DATABASE]))}. MCP, API, Skills and Tools were not changed.{kept}"

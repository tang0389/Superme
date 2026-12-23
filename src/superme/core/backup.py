"""Backups by module: data modules as SQLite, resources as YAML without keyring values; restores that keep what they replace."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import zipfile
import zlib
from contextlib import suppress
from datetime import date, datetime, timezone
from pathlib import Path, PurePosixPath
from uuid import uuid4

import yaml

from . import icons, safe_yaml
from .errors import HubError
from .locking import InstanceLock
from .paths import RuntimePaths
from .store import SCHEMA_VERSION

FORMAT, FORMAT_VERSION, READABLE = "superme-backup", 2, (1, 2)  # format 2 holds one file per module; format 1 still restores
DAILY, KEEP = re.compile(r"superme\.sqlite\.bak\.(\d{8})(\.partial)?"), 7  # the whole-database copies, no longer made
DAILY_ZIP = re.compile(r"superme-backup-(\d{8})\.zip(\.partial)?")  # one backup per local day, the newest KEEP kept
# Backups and restores go by module. A data module is a SQLite file holding only its own rows (parents first);
# a resource module is YAML recording how each resource was added, without any value kept in the keyring.
DATA = {"memory": ("memory_entries", "memory_history", "memory_details", "memory_topics", "memory_topic_entries"),
        "library": ("library_folders",),
        "graph": ("graph_nodes", "graph_papers", "graph_identifiers", "graph_relations", "graph_attachments", "graph_records",
                  "graph_record_links", "graph_results", "graph_log"),
        "wiki": ("wiki_pages", "wiki_history")}
RESOURCES = ("mcp", "api", "tools", "skills")
MODULES = (*DATA, *RESOURCES)
KEPT = tuple(table for tables in DATA.values() for table in tables)
COUNTS = {"memory": "memory_entries", "library": "library_folders", "graph": "graph_nodes", "wiki": "wiki_pages",
          "mcp": "mcp_servers", "api": "api_connections", "tools": "tools", "skills": "skills"}
LABELS = {"memory": (("memories", "memory_entries"), ("memory topics", "memory_topics")), "library": (("library folders", "library_folders"),),
          "graph": (("graph nodes", "graph_nodes"),), "wiki": (("wiki pages", "wiki_pages"),)}
TABLES = {"mcp": "mcp_servers", "api": "api_connections", "tools": "tools", "skills": "skills"}
RESULT = "restore-result.json"  # how the last restore chosen in Settings ended
PENDING, SQLITE, UPLOAD_LIMIT = "restore-pending", b"SQLite format 3\x00", 256 << 20
UNPACKED_LIMIT, MANIFEST_LIMIT, YAML_LIMIT = 2 << 30, 32 << 20, 16 << 20  # what a backup may hold once unpacked
UPLOAD = re.compile(r"[0-9a-f]{32}")  # an uploaded backup, kept between checking it and restoring it
CACHES = ("skill_downloads", "tool_caches", "old_logs", "cached_images")  # what Clear cache may remove (images)
DATABASE, SETTINGS, SKILLS, CHECKLIST = "state/superme.sqlite", "config/settings.yaml", "skills", "resources.html"  # the last: format 1 only


def modules(value) -> tuple[str, ...]:
    """The chosen modules in their fixed order; None means all."""
    if value is None:
        return MODULES
    if not isinstance(value, (list, tuple)) or not value or any(item not in MODULES for item in value):
        raise HubError("validation_error", "Invalid resource fields.", 422)
    return tuple(module for module in MODULES if module in value)


def stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def _copy(database: Path, target: sqlite3.Connection) -> None:
    """A consistent copy through SQLite's online backup, taken while other connections may write."""
    source = sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)  # as_uri escapes '#', '?' and '%' in the path
    try:
        source.backup(target)
    finally:
        source.close()


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


def _home(value, out: bool):
    """Paths under this Mac's home folder travel as ~ (at the start of a value or after '=' or ':'), so a
    restore under another user name finds them under its own."""
    if isinstance(value, list):
        return [_home(item, out) for item in value]
    if isinstance(value, dict):
        return {key: _home(item, out) for key, item in value.items()}
    if not isinstance(value, str):
        return value
    home = str(Path.home())
    if out:
        return re.sub(rf"(^|[=:]){re.escape(home)}(?=[/:]|$)", lambda match: match.group(1) + "~", value)
    return re.sub(r"(^|[=:])~(?=[/:]|$)", lambda match: match.group(1) + home, value)


def _extras(items: dict, names: dict) -> dict:
    """Env or headers as added: plain text as typed, a named credential by its name, a value kept in the keyring as {stored: true}."""
    out = {}
    for name, item in (items or {}).items():
        if isinstance(item, dict) and "credential" in item:
            out[name] = {"credential": names.get(item["credential"], item["credential"]), **({"prefix": item["prefix"]} if item.get("prefix") else {})}
        else:
            out[name] = {"stored": True} if isinstance(item, dict) else item
    return out


def _resources(connection: sqlite3.Connection, module: str, root: Path) -> list[dict]:
    """Each resource of one module as the user added it; never a keyring value. An MCP server's default working
    directory (this machine's root, filled in when none was typed) is left out, so another Mac uses its own."""
    names = dict(connection.execute("SELECT id, name FROM credentials"))
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute(f"SELECT r.name, r.description, r.enabled, x.* FROM resources r JOIN {TABLES[module]} x "
                                  "ON x.resource_id = r.id ORDER BY r.created_at, r.id").fetchall()
    finally:
        connection.row_factory = None
    out = []
    for row in rows:
        item = {"name": row["name"], "description": row["description"], "enabled": bool(row["enabled"])}
        if module in ("mcp", "tools"):
            config = dict(_json(row["config"]))
            if module == "mcp" and config.get("cwd") == str(root):
                del config["cwd"]
            for key in ("env", "headers"):
                if key in config:
                    config[key] = _extras(config[key], names)
            if isinstance(config.get("auth"), dict) and "client_secret" in config["auth"]:
                config["auth"] = dict(config["auth"], client_secret=_extras({"s": config["auth"]["client_secret"]}, names)["s"])
            item["config"] = _home(config, out=True)
            if module == "mcp":  # the selected tools; null for a server that was never tested
                item["tools"] = [tool["name"] for tool in _json(row["tools"]) if tool["selected"]] if _json(row["tools"]) else None
        elif module == "api":
            auth = {"type": row["auth_type"]}
            if row["auth_type"] == "header":
                auth["name"] = row["auth_header"]
            if row["auth_type"] != "none":
                auth["credential"] = names.get(row["credential_id"], row["credential_id"])
            keys = ("name", "method", "path", "description", "capability", "input_schema", "sample", "enabled")
            item.update(base_url=row["base_url"], auth=auth, headers=_json(row["headers"]),
                        endpoints=[{key: point[key] for key in keys if point.get(key) is not None} for point in _json(row["endpoints"])])
        else:
            item = {"name": row["skill_name"], "enabled": bool(row["enabled"]), "collection": row["collection"], "origin": row["origin"],
                    "commit": row["commit"], "source": _home(row["source_path"], out=True), "id": row["resource_id"]}
        out.append(item)
    return out


def _skill_files(paths: RuntimePaths, skills: list[dict]) -> dict[str, bytes]:
    """The copy of each skill Superme keeps, as skills/<name>/<file>; links are not followed."""
    files = {}
    for skill in skills:
        root = paths.data / SKILLS / skill.pop("id") / skill["name"]
        for directory, folders, names in os.walk(root):
            folders.sort()
            for name in sorted(names):
                path = Path(directory) / name
                if path.is_file() and not path.is_symlink():
                    files[f"{SKILLS}/{skill['name']}/{path.relative_to(root).as_posix()}"] = path.read_bytes()
    return files


def _yaml(module: str, items: list[dict]) -> bytes:
    note = {"mcp": "MCP servers", "api": "API connections", "tools": "Tools", "skills": "Skills"}[module]
    head = (f"# Superme {note}, as added. Values kept in the Keychain are not here ({{stored: true}}); a restore lists them to fill in.\n"
            "# ~ is the home folder of the Mac restoring. This file may be edited before a restore.\n")
    return (head + yaml.safe_dump(items, allow_unicode=True, sort_keys=False)).encode("utf-8")


def _reduced(full: sqlite3.Connection, tables: tuple[str, ...]) -> bytes:
    """A snapshot whose only rows are the given tables' (every other table emptied, then vacuumed so nothing deleted stays in the file)."""
    target = sqlite3.connect(":memory:")
    try:
        full.backup(target)
        names = [row[0] for row in target.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                                  "AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'memory_fts%'")]
        for name in names:
            if name not in tables:
                target.execute(f'DELETE FROM "{name}"')
        target.execute("INSERT INTO memory_fts(memory_fts) VALUES ('rebuild')")  # no words of deleted entries stay in the index
        target.commit()
        target.execute("VACUUM")
        return target.serialize()
    finally:
        target.close()


def daily(paths: RuntimePaths, today: date | None = None) -> None:
    """today's backup ZIP in backups/daily; only the newest KEEP stay; the whole-database copies are removed."""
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


def create(paths: RuntimePaths, chosen=None) -> bytes:
    """ZIP bytes with manifest.json and one file per chosen module (all when none are given)."""
    paths.validate()
    chosen = modules(chosen)
    full = sqlite3.connect(":memory:")
    try:
        _copy(paths.database, full)
        schema = full.execute("PRAGMA user_version").fetchone()[0]
        files: dict[str, bytes] = {}
        for module in chosen:
            if module in DATA:
                files[f"{module}.sqlite"] = _reduced(full, DATA[module])
                continue
            items = _resources(full, module, paths.root)
            if module == "skills":
                files.update(_skill_files(paths, items))
            files[f"{module}.yaml"] = _yaml(module, items)
    finally:
        full.close()
    manifest = {"format": FORMAT, "format_version": FORMAT_VERSION, "schema_version": schema,
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"), "modules": list(chosen),
                "files": [{"path": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()} for name, data in sorted(files.items())]}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, indent=2))
        for name, data in sorted(files.items()):
            archive.writestr(name, data)
    return buffer.getvalue()


def current(paths: RuntimePaths) -> list[dict]:
    """How many items each module holds now (the Back up dialog)."""
    connection = sqlite3.connect(f"{paths.database.as_uri()}?mode=ro", uri=True)
    try:
        return [{"key": module, "count": connection.execute(f'SELECT COUNT(*) FROM "{COUNTS[module]}"').fetchone()[0]} for module in MODULES]
    finally:
        connection.close()


class RestoreError(Exception):
    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


def _allowed(name: str, version: int) -> bool:
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or not path.parts or any(part in ("", ".") for part in name.split("/")):
        return False  # an empty or "." segment (skills/b//abs) must not slip through PurePosixPath's collapsing; "\\" is
        # an ordinary character in a macOS file name (a skill may hold one), and skill files are written only inside the scratch folder
    if path.parts[0] == SKILLS and len(path.parts) > 1:  # format 1 ZIPs carry skills too; a restore ignores them there
        return True
    if version == 1:
        return name in (DATABASE, SETTINGS, CHECKLIST)  # older ZIPs carry settings
    return name in {f"{module}.sqlite" for module in DATA} | {f"{module}.yaml" for module in RESOURCES}


def _schema(data: bytes) -> int:
    connection = sqlite3.connect(":memory:")
    try:
        connection.deserialize(data)
        return connection.execute("PRAGMA user_version").fetchone()[0]
    except sqlite3.Error:
        raise RestoreError("The database in the backup cannot be opened.") from None
    finally:
        connection.close()


def _member(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    """One file of the ZIP, read in steps: a ZIP that names a smaller size than it unpacks to never fills the memory."""
    data = bytearray()
    with archive.open(info) as handle:
        while block := handle.read(1 << 20):
            data += block
            if len(data) > info.file_size:
                raise ValueError
    return bytes(data)


def _read(archive_path) -> tuple[dict, dict[str, bytes]]:
    try:
        with zipfile.ZipFile(archive_path) as archive:
            entries = [info for info in archive.infolist() if not info.is_dir()]
            if any((info.external_attr >> 16) & 0o170000 == 0o120000 for info in entries):
                raise RestoreError("The backup contains a symbolic link.")
            if sum(info.file_size for info in entries) > UNPACKED_LIMIT or archive.getinfo("manifest.json").file_size > MANIFEST_LIMIT:
                raise RestoreError("The backup is too large once unpacked.")
            manifest = json.loads(_member(archive, archive.getinfo("manifest.json")))
            files = {info.filename: _member(archive, info) for info in entries if info.filename != "manifest.json"}
    except RestoreError:
        raise
    except (OSError, KeyError, ValueError, RecursionError, NotImplementedError, RuntimeError, zlib.error, zipfile.BadZipFile):
        raise RestoreError("The file is not a readable Superme backup.") from None
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT or manifest.get("format_version") not in READABLE:
        raise RestoreError("Unknown backup format.")
    version, schema = manifest["format_version"], manifest.get("schema_version")
    if type(schema) is not int or schema > SCHEMA_VERSION:
        raise RestoreError("The backup comes from a newer Superme; update Superme first.")
    listed = manifest.get("files")
    if not isinstance(listed, list) or not all(isinstance(item, dict) for item in listed):
        raise RestoreError("The backup manifest is damaged.")
    names = [item.get("path") for item in listed]
    chosen = manifest.get("modules") if version > 1 else ["database"]
    if version > 1 and (not isinstance(chosen, list) or not chosen or any(module not in MODULES for module in chosen)
                        or any(f"{module}.{'sqlite' if module in DATA else 'yaml'}" not in files for module in chosen)):
        raise RestoreError("The backup manifest is damaged.")
    if len(set(names)) != len(names) or set(names) != set(files) or version == 1 and DATABASE not in files:
        raise RestoreError("The backup files do not match its manifest.")
    for item in listed:
        name = item["path"]
        if not isinstance(name, str) or not _allowed(name, version):
            raise RestoreError("The backup contains a path outside the data directory.")
        if version > 1 and name.endswith(".yaml"):
            continue  # edited by hand or by an AI before a restore; every entry still goes through the add path
        if item.get("size") != len(files[name]) or item.get("sha256") != hashlib.sha256(files[name]).hexdigest():
            raise RestoreError("A file in the backup is damaged (size or checksum mismatch).")
    for name, data in files.items():
        if (name == DATABASE or name.endswith(".sqlite")) and _schema(data) != schema:
            raise RestoreError("The backup manifest does not match its database.")
    return manifest, files


def _read_copy(data: bytes) -> dict[str, bytes]:
    """A daily copy is a bare Superme database; nothing newer than this code."""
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
    """The files a backup restores: a bare daily copy or a ZIP of either format, checked the same way."""
    return _read_copy(data) if data[:16] == SQLITE else _read(io.BytesIO(data))[1]


def _sources(files: dict[str, bytes]) -> dict[str, bytes]:
    """Module -> its file; a format 1 ZIP or a bare copy holds the four data modules in one database (tables it lacks are empty)."""
    if DATABASE in files:
        return {module: files[DATABASE] for module in DATA}
    return {module: files[f"{module}.{'sqlite' if module in DATA else 'yaml'}"] for module in MODULES
            if f"{module}.{'sqlite' if module in DATA else 'yaml'}" in files}


def _count(data: bytes, table: str) -> int:
    connection = sqlite3.connect(":memory:")
    try:
        connection.deserialize(data)
        return connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    except sqlite3.Error:  # a table this backup's version did not have yet
        return 0
    finally:
        connection.close()


def contents(path: Path) -> list[dict]:
    """The modules a backup holds and how many items each has (the Restore dialog)."""
    try:
        sources = _sources(_files(path.read_bytes()))
    except OSError:
        raise HubError("invalid_backup", "The file is not a readable Superme backup.", 422) from None
    except RestoreError as exc:
        raise HubError("invalid_backup", str(exc), 422) from None
    out = []
    for module, data in sources.items():
        if module in DATA:
            out.append({"key": module, "count": _count(data, COUNTS[module])})
        else:
            try:
                listed = safe_yaml.load(data.decode("utf-8"), YAML_LIMIT)
            except (yaml.YAMLError, UnicodeDecodeError):
                raise HubError("invalid_backup", f"{module}.yaml in the backup cannot be read.", 422) from None
            out.append({"key": module, "count": len(listed) if isinstance(listed, list) else 0})
    return out


def upload_target(paths: RuntimePaths) -> tuple[str, Path, int]:
    """A backup uploaded to be checked, kept until it is restored or the next start."""
    token = uuid4().hex
    path = paths.data / f"restore-upload.{token}"
    return token, path, os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)


def located(paths: RuntimePaths, token) -> tuple[Path, bool]:
    """(file, uploaded) for a daily backup's name or an upload's token."""
    if isinstance(token, str) and (match := DAILY_ZIP.fullmatch(token)) and not match[2]:
        path, uploaded = paths.data / "backups" / "daily" / token, False
    elif isinstance(token, str) and UPLOAD.fullmatch(token):
        path, uploaded = paths.data / f"restore-upload.{token}", True
    else:
        raise HubError("not_found", "Backup copy not found.", 404)
    if not path.is_file():
        raise HubError("not_found", "Backup copy not found.", 404)
    return path, uploaded


def _plain(values, names: dict, needs: list, missing: list) -> dict:
    """Env or headers for the add path: named credentials by this Superme's ids; keyring values left out and listed, and so
    is a credential whose name several have here (id None): the user picks which one."""
    kept = {}
    for name, item in (values or {}).items():
        if isinstance(item, dict) and (item.get("stored") or "credential" in item and names.get(item["credential"], "") is None):
            needs.append(name)
        elif isinstance(item, dict) and "credential" in item:
            if item["credential"] not in names:
                missing.append(str(item["credential"]))
            else:
                kept[name] = {"credential": names[item["credential"]], **({"prefix": item["prefix"]} if item.get("prefix") else {})}
        else:
            kept[name] = item
    return kept


def _switches(item: dict) -> dict | None:
    """The switch and selected tools an MCP server had in the backup; None when it was never tested there. A backup made before
    they were recorded leaves the server off, whatever its first test finds."""
    if "tools" not in item:
        return {"enabled": False, "tools": None}
    if item["tools"] is None:
        return None
    if not isinstance(item["tools"], list) or not all(isinstance(name, str) for name in item["tools"]):
        raise ValueError
    return {"enabled": item.get("enabled") is True, "tools": item["tools"]}


def _resource(state, module: str, item: dict, names: dict, files: dict, scratch: Path) -> dict:
    """One resource through the same add path as the UI."""
    needs, missing = [], []
    if module == "skills":
        if PurePosixPath(item["name"]).parts != (item["name"],) or item["name"] in (".", ".."):
            return {"result": "refused", "reason": "Unreadable entry."}
        prefix = f"{SKILLS}/{item['name']}/"
        source = scratch / str(len(list(scratch.iterdir())))
        for name, data in files.items():
            if name.startswith(prefix):
                target = source / item["name"] / name[len(prefix):]
                if not target.resolve().is_relative_to(source.resolve()):  # never outside the scratch folder
                    return {"result": "refused", "reason": "Unreadable entry."}
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        if not (source / item["name"] / "SKILL.md").is_file():
            return {"result": "refused", "reason": "The skill's files are not in this backup."}
        state.skills.restored(source / item["name"], dict(item, source=_home(item.get("source"), out=False)))
        return {"result": "added"}
    if module == "api":
        auth = dict(item.get("auth") or {"type": "none"})
        if auth.get("type") in ("bearer", "header"):
            if auth.get("credential") not in names:
                return {"result": "credential_missing", "needs": [str(auth.get("credential"))]}
            if names[auth["credential"]] is None:
                return {"result": "refused", "reason": f"Several credentials are named {auth['credential']}; rename all but one, then restore again."}
            auth["credential_id"] = names[auth.pop("credential")]
        payload = {key: item[key] for key in ("name", "description", "base_url", "headers", "endpoints") if key in item}
        state.api_gateway.create(payload | {"auth": auth})
        return {"result": "added"}
    config = _home(dict(item.get("config") or {}), out=False)
    for key in ("env", "headers"):
        if key in config:
            config[key] = _plain(config[key], names, needs, missing)
            if not config[key]:
                del config[key]
    auth = config.get("auth")
    if isinstance(auth, dict) and "client_secret" in auth:
        secret = _plain({"OAuth client secret": auth["client_secret"]}, names, needs, missing)
        config["auth"] = {key: value for key, value in auth.items() if key != "client_secret"} | (
            {"client_secret": secret["OAuth client secret"]} if secret else {})
    if missing:
        return {"result": "credential_missing", "needs": sorted(set(missing))}
    if module == "tools" and isinstance(config.get("file"), str) and not Path(config["file"]).is_file():
        return {"result": "refused", "reason": f"File not found: {config['file']}"}
    if isinstance(config.get("cwd"), str) and not Path(config["cwd"]).is_dir():
        return {"result": "refused", "reason": f"Working directory not found: {config['cwd']}"}
    payload = {"name": item["name"], "description": item.get("description", ""), "config": config}
    if module == "tools":
        state.tools.create(payload)
    else:
        state.mcp_manager.create(payload, _switches(item))
    return {"result": "added", **({"needs": needs} if needs else {})}


def restore_resources(state, paths: RuntimePaths, path: Path, chosen) -> list[dict]:
    """Fill gaps from the backup's resource modules in the running Superme: same names are skipped, every item reported."""
    try:
        files = _files(path.read_bytes())
    except (OSError, RestoreError):
        raise HubError("invalid_backup", "The file is not a readable Superme backup.", 422) from None
    sources = _sources(files)
    names: dict[str, str | None] = {}
    for credential in state.credentials.list():  # names are not unique: a shared one names no credential
        names[credential["name"]] = None if credential["name"] in names else credential["id"]
    listing = {"mcp": state.mcp_manager.list, "api": state.api_gateway.list, "tools": state.tools.list, "skills": state.skills.list}
    out = []
    scratch = paths.data / f"restore-skills.{uuid4().hex}"
    scratch.mkdir(mode=0o700)
    try:
        for module in (module for module in RESOURCES if module in chosen and module in sources):
            try:
                listed = safe_yaml.load(sources[module].decode("utf-8"), YAML_LIMIT) or []
            except (yaml.YAMLError, UnicodeDecodeError):
                out.append({"module": module, "name": "", "result": "refused", "reason": f"{module}.yaml cannot be read."})
                continue
            taken = {item["skill_name"] if module == "skills" else item["name"] for item in listing[module]()}
            for item in listed if isinstance(listed, list) else []:
                if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                    out.append({"module": module, "name": "", "result": "refused", "reason": "Unreadable entry."})
                    continue
                if item["name"] in taken:
                    out.append({"module": module, "name": item["name"], "result": "exists"})
                    continue
                try:
                    result = _resource(state, module, item, names, files, scratch)
                except HubError as exc:
                    result = {"result": "exists" if exc.status_code == 409 else "refused", "reason": exc.message}
                except (TypeError, AttributeError, ValueError, KeyError):  # an entry edited into another shape
                    result = {"result": "refused", "reason": "Unreadable entry."}
                except OSError:  # a file or folder this user cannot enter is that item's refusal, not the whole restore's
                    result = {"result": "refused", "reason": "A file or folder it names cannot be read."}
                if result["result"] == "added":
                    taken.add(item["name"])
                out.append({"module": module, "name": item["name"], **result})
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return out


def copies(paths: RuntimePaths) -> list[dict]:
    """The daily backups, newest first."""
    folder = paths.data / "backups" / "daily"
    found = sorted(((match[1], path) for path in (folder.iterdir() if folder.is_dir() else ())
                    if (match := DAILY_ZIP.fullmatch(path.name)) and not match[2]), reverse=True)
    return [{"name": path.name, "date": f"{day[:4]}-{day[4:6]}-{day[6:]}", "size": path.stat().st_size} for day, path in found]


def upload_path(paths: RuntimePaths) -> tuple[Path, int]:
    """A new private file for an upload; concurrent requests never share one."""
    path = paths.data / f"{PENDING}.{uuid4().hex}.partial"
    return path, os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)


def stage(paths: RuntimePaths, *, copy: str | None = None, upload: Path | None = None, chosen=None) -> None:
    """A daily copy or an uploaded file, checked like --restore, kept as restore-pending for the next start.
    Read from the file, never copied whole in memory, so a large backup does not hold the interpreter for long.
    the chosen data modules go beside it in restore-pending.modules; without it every data module is restored."""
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
    target, choice = paths.data / PENDING, paths.data / f"{PENDING}.modules"
    (paths.data / RESULT).unlink(missing_ok=True)  # the outcome of an earlier one is not this one's
    if chosen is None:
        choice.unlink(missing_ok=True)
    else:
        partial = choice.with_name(choice.name + ".partial")
        partial.write_text(json.dumps([module for module in modules(chosen) if module in DATA]))
        os.replace(partial, choice)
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
    """Run by `python -m superme` before the backend starts; a refused restore keeps the data and drops the file.
    uploads checked in Settings but never restored are removed here."""
    for left in data_dir.glob("restore-upload.*"):
        left.unlink(missing_ok=True)
    pending, choice = data_dir / PENDING, data_dir / f"{PENDING}.modules"
    if not pending.is_file():
        choice.unlink(missing_ok=True)
        return None
    applying, kept = pending.with_name(PENDING + ".applying"), False
    os.replace(pending, applying)  # applied at most once, whatever fails afterwards
    outcome = "failed"
    try:
        try:
            chosen = json.loads(choice.read_text()) if choice.is_file() else None
        except (OSError, ValueError):  # never widen a restore to modules the user did not choose
            raise RestoreError("The modules chosen for this restore could not be read; nothing was changed.") from None
        if chosen is not None and not chosen:
            raise RestoreError("The modules chosen for this restore could not be read; nothing was changed.")
        message = restore(data_dir, applying, chosen)
        outcome = "restored"
        return message
    except RestoreError as exc:
        if exc.code == 2:  # another Superme holds the data directory: try again at the next start
            os.replace(applying, pending)
            kept = True
        raise
    finally:
        applying.unlink(missing_ok=True)
        if not kept:
            choice.unlink(missing_ok=True)
            with suppress(OSError):
                _write_result(data_dir / RESULT, outcome)


def _write_result(path: Path, outcome: str) -> None:
    partial = path.with_name(path.name + ".partial")
    partial.unlink(missing_ok=True)
    with os.fdopen(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "w") as handle:
        json.dump({"result": outcome}, handle)
    os.replace(partial, path)


def last_result(paths: RuntimePaths) -> str | None:
    """How the last restore chosen in Settings ended at the start that applied it: restored, failed, or None if there was none."""
    try:
        with os.fdopen(os.open(paths.data / RESULT, os.O_RDONLY | os.O_NOFOLLOW)) as handle:
            value = json.load(handle)
    except (OSError, ValueError):
        return None
    return value.get("result") if isinstance(value, dict) and value.get("result") in ("restored", "failed") else None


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
    """The size of each clearable category, in bytes."""
    return [{"key": key, "size": sum(_size(path) for path in _cache_paths(paths, key))} for key in CACHES]


def clear(paths: RuntimePaths, keys: list[str]) -> list[dict]:
    """Remove only the chosen categories; a file that cannot be removed is skipped."""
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


def _counts(sources: dict[str, bytes], chosen) -> list[str]:
    return [f"{_count(sources[module], table)} {label}" for module in chosen for label, table in LABELS[module]]


def _transplant(paths: RuntimePaths, sources: dict[str, bytes]) -> None:
    """Bring each module file to this schema on a private copy, then replace only those modules' tables in one transaction
    Memory restored: its full-text index is rebuilt and every entry indexed again."""
    from .store import SQLiteStore

    def migrate(target: RuntimePaths) -> None:
        store = SQLiteStore(target)
        try:
            store.migrate()
        finally:
            store.close()

    work = paths.data / f"{PENDING}.{uuid4().hex}.work"
    try:
        work.mkdir(mode=0o700)
        databases, index = [], {}
        for module, data in sources.items():
            if id(data) not in index:  # a format 1 backup: one database for all four modules
                work_paths = RuntimePaths.from_data_dir(work / str(len(databases)))
                work_paths.prepare()
                work_paths.database.write_bytes(data)
                migrate(work_paths)
                index[id(data)] = len(databases)
                databases.append(work_paths.database)
        migrate(paths)  # a fresh data directory gets its database here
        connection = sqlite3.connect(paths.database, isolation_level=None)
        try:
            for number, database in enumerate(databases):
                connection.execute(f"ATTACH DATABASE ? AS backup{number}", (str(database),))
            connection.execute("BEGIN IMMEDIATE")
            try:
                for module in sources:
                    for table in reversed(DATA[module]):
                        connection.execute(f'DELETE FROM main."{table}"')
                for module, data in sources.items():
                    backup = f"backup{index[id(data)]}"
                    for table in DATA[module]:
                        mine = {row[1] for row in connection.execute(f'PRAGMA main.table_info("{table}")')}
                        columns = ", ".join(f'"{row[1]}"' for row in connection.execute(f'PRAGMA {backup}.table_info("{table}")') if row[1] in mine)
                        connection.execute(f'INSERT INTO main."{table}" ({columns}) SELECT {columns} FROM {backup}."{table}"')
                if "memory" in sources:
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


def _move_database(paths: RuntimePaths, source: Path, target: Path) -> None:
    """The database file with its journal files; the journals first, so a cut-off move never leaves the database without them."""
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    for suffix in ("-wal", "-shm", "-journal", ""):
        path = source / (paths.database.name + suffix)
        if path.exists():
            os.rename(path, target / path.name)


def _is_newer(database: Path) -> bool:
    if not database.exists():
        return False
    connection = sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)
    try:
        return connection.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION
    except sqlite3.Error:
        return False  # the restore itself reports a database it cannot open
    finally:
        connection.close()


def restore(data_dir: Path, archive_path: Path, chosen=None, *, rebuild: bool = False) -> str:
    """Replace data with the backup while no backend runs; the whole current database is kept in backups/pre-restore-* first.
    only the chosen data modules (all the backup holds when none are given); resources, clients, settings and skill files stay.
    rebuild (--restore on the command line): a database written by a newer Superme cannot be read, so it is moved aside as it is
    and the backup goes into a new one."""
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
        held = _sources(_files(data))
        try:
            wanted = modules(chosen)
        except HubError:
            raise RestoreError("Unknown module.") from None
        sources = {module: held[module] for module in wanted if module in DATA and module in held}
        if not sources:
            raise RestoreError("The backup holds none of the chosen modules.")
        aside = paths.data / "backups" / f"pre-restore-{stamp()}"
        for number in range(2, 1000):  # never reuse the folder of an earlier restore in the same second
            if not aside.exists():
                break
            aside = aside.with_name(f"pre-restore-{stamp()}-{number}")
        qdrant, vectors = paths.data / "memory" / "qdrant", aside / "memory" / "qdrant"
        newer = _is_newer(paths.database)
        if newer and not rebuild:
            raise RestoreError("The data here comes from a newer Superme; update Superme first.")
        try:
            if newer:
                _move_database(paths, paths.database.parent, aside / "state")
            elif paths.database.exists():
                (aside / "state").mkdir(mode=0o700, parents=True)
                copy = sqlite3.connect(aside / "state" / "superme.sqlite")
                try:
                    _copy(paths.database, copy)
                finally:
                    copy.close()
            if (newer or "memory" in sources) and qdrant.exists():  # the vectors are not in backups; restored entries are indexed again
                vectors.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                os.rename(qdrant, vectors)
            _transplant(paths, sources)
        except Exception:
            if vectors.exists() and not qdrant.exists():
                with suppress(OSError):
                    os.rename(vectors, qdrant)
            if newer and (aside / "state" / paths.database.name).exists():
                for suffix in ("-wal", "-shm", "-journal", ""):  # what the failed restore began
                    Path(f"{paths.database}{suffix}").unlink(missing_ok=True)
                _move_database(paths, aside / "state", paths.database.parent)
            if not vectors.exists():  # nothing of the user's is only there: the current data was kept in place
                shutil.rmtree(aside, ignore_errors=True)
            raise RestoreError("Restore failed; the current data was kept.") from None
    finally:
        lock.close()
    if newer:
        return (f"Restored {', '.join(_counts(sources, sources))} into a new database. The one here was made by a newer Superme and is kept in "
                f"{aside}; everything else in it (MCP, API, Skills, Tools, clients) starts empty (restore those from Settings).")
    kept = f" The data it replaced is kept in {aside}." if aside.exists() else ""
    others = [module.capitalize() for module in DATA if module not in sources]
    unchanged = f" {', '.join(others)} were not changed." if others else ""
    return f"Restored {', '.join(_counts(sources, sources))}.{unchanged} MCP, API, Skills and Tools were not changed (restore those from Settings).{kept}"



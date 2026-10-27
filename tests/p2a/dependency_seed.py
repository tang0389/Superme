"""Explicit dependency-only bytecode preparation for ordinary P2a test cases.

Cold gates must not call this module. No application, fixture, database, config,
selection, environment, deadline, or upstream session is prepared here.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import importlib.metadata
import importlib.util
import json
import marshal
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import sysconfig
import tomllib
from typing import Iterator


_FORMAT = 1
_CACHE = Path(".cache/pycache/subergar")
_MANIFEST_KEYS = {
    "format", "project_root", "source_cache_root", "python", "cache_tag",
    "lock_sha256", "files", "file_count", "bytes",
}
_FILE_KEYS = {"path", "source", "source_kind", "distribution", "sha256", "size"}
_HEX = re.compile(r"[0-9a-f]{64}\Z")


class SeedError(ValueError):
    """The seed, interpreter, lock, or path failed a preparation boundary."""


@dataclass(frozen=True)
class Seed:
    """A pinned on-disk manifest and independent ordinary-file bytecode copies."""

    root: Path
    manifest_sha256: str
    project_root: Path

    @property
    def manifest_path(self) -> Path:
        return self.root / "manifest.json"

    @property
    def cache_root(self) -> Path:
        return self.root / "cache"


def _absolute(value: Path) -> Path:
    try:
        path = Path(value)
    except (TypeError, ValueError) as exc:
        raise SeedError("A filesystem path is required") from exc
    if not path.is_absolute() or ".." in path.parts or "\x00" in str(path):
        raise SeedError("An absolute path without parent traversal is required")
    return path


def _inside(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


@contextmanager
def _directory(path: Path, *, create: bool = False) -> Iterator[int]:
    """Walk every parent with no-follow directory descriptors, including ancestors."""
    path = _absolute(path)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor, flags)
    try:
        for part in path.parts[1:]:
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise SeedError("A required directory is missing") from None
                try:
                    os.mkdir(part, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    except OSError as exc:
        raise SeedError("An unsafe or inaccessible directory was rejected") from exc
    finally:
        os.close(fd)


def _read(path: Path) -> bytes:
    """Read a stable regular single-link file without following any path links."""
    path = _absolute(path)
    with _directory(path.parent) as parent:
        try:
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                         dir_fd=parent)
        except OSError as exc:
            raise SeedError("A required regular file is unavailable") from exc
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                raise SeedError("Only regular single-link files are allowed")
            with os.fdopen(fd, "rb", closefd=False) as stream:
                data = stream.read()
            after = os.fstat(fd)
            signature = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_nlink)
            if signature(before) != signature(after) or len(data) != after.st_size:
                raise SeedError("A source file changed while it was read")
            return data
        finally:
            os.close(fd)


def _new_file(path: Path, data: bytes) -> bool:
    """Create without replacement; preserve only a safe byte-identical file."""
    with _directory(path.parent, create=True) as parent:
        try:
            fd = os.open(path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=parent)
        except FileExistsError:
            if _read(path) != data:
                raise SeedError("An existing different file cannot be overwritten")
            return False
        except OSError as exc:
            raise SeedError("A destination file could not be created safely") from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise SeedError("The destination is not an independent regular file")
            with os.fdopen(fd, "wb", closefd=False) as stream:
                stream.write(data)
                stream.flush()
            if os.fstat(fd).st_nlink != 1:
                raise SeedError("The destination acquired an additional link")
        finally:
            os.close(fd)
    return True


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json(data: dict) -> bytes:
    return (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _roots(project: Path) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    def roots(keys: tuple[str, ...]) -> tuple[Path, ...]:
        result = tuple(dict.fromkeys(_absolute(Path(sysconfig.get_path(k))) for k in keys))
        for root in result:
            if not _inside(root, project / ".local"):
                raise SeedError("Python must use this project's managed installation")
            with _directory(root):
                pass
        return result
    return roots(("stdlib", "platstdlib")), roots(("purelib", "platlib"))


def _catalog(project: Path) -> tuple[str, tuple[Path, ...], tuple[Path, ...], dict[Path, str]]:
    stdlib, libraries = _roots(project)
    lock_bytes = _read(project / "uv.lock")
    try:
        lock = tomllib.loads(lock_bytes.decode())
        locked = {
            (_normalize(p["name"]), p["version"])
            for p in lock["package"]
            if "registry" in p.get("source", {})
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise SeedError("The project lock is invalid") from exc
    sources: dict[Path, str] = {}
    for library in libraries:
        for entry in sorted(library.iterdir()):
            if not entry.name.endswith(".dist-info"):
                continue
            with _directory(entry):
                pass
            # Check metadata and its parents before the public metadata reader uses them.
            _read(entry / "METADATA")
            _read(entry / "RECORD")
            dist = importlib.metadata.PathDistribution(entry)
            name = _normalize(dist.metadata.get("Name", ""))
            if (name, dist.version) not in locked:
                continue
            label = f"{name}=={dist.version}"
            for relative in dist.files or ():
                if relative.suffix != ".py" or relative.is_absolute() or ".." in relative.parts:
                    continue
                source = _absolute(Path(dist.locate_file(relative)))
                if any(_inside(source, base) for base in libraries):
                    sources[source] = label
    return _digest(lock_bytes), stdlib, libraries, sources


def _classify(source: Path, stdlib: tuple[Path, ...], libraries: tuple[Path, ...],
              sources: dict[Path, str]) -> tuple[str, str | None] | None:
    if source.suffix != ".py":
        return None
    if any(_inside(source, base) for base in libraries):
        label = sources.get(source)
        return ("dependency", label) if label else None
    if any(_inside(source, base) for base in stdlib):
        return "stdlib", None
    return None


def _cache_prefix(project: Path) -> Path:
    if not sys.pycache_prefix:
        raise SeedError("An explicit managed parent bytecode cache is required")
    prefix = _absolute(Path(sys.pycache_prefix))
    if not _inside(prefix, project) or prefix == project:
        raise SeedError("The parent bytecode cache must be inside the project")
    with _directory(prefix):
        pass
    return prefix


def _target(path: Path, project: Path, protected: tuple[Path, ...]) -> Path:
    path = _absolute(path)
    if not _inside(path, project) or path == project:
        raise SeedError("The destination must be a child of the project")
    if any(_inside(path, p) or _inside(p, path) for p in protected):
        raise SeedError("The destination overlaps managed source or cache data")
    # Validate existing parents without creating anything during preflight.
    ancestor = path
    while not ancestor.exists() and not ancestor.is_symlink():
        ancestor = ancestor.parent
    with _directory(ancestor):
        pass
    return path


def _relative(value: object) -> str:
    if not isinstance(value, str) or not value or "\\" in value:
        raise SeedError("A manifest cache path is invalid")
    path = PurePosixPath(value)
    if path.is_absolute() or any(p in (".", "..") for p in value.split("/")) or "//" in value:
        raise SeedError("A manifest cache path escapes its boundary")
    if path.suffix != ".pyc" or str(path) != value:
        raise SeedError("A manifest entry must name one bytecode file")
    return value


def _layout(source: Path, prefix: Path) -> str:
    try:
        original = Path(importlib.util.cache_from_source(str(source)))
        if Path(importlib.util.source_from_cache(str(original))) != source:
            raise ValueError
        return _relative(original.relative_to(prefix).as_posix())
    except (ValueError, TypeError) as exc:
        raise SeedError("Bytecode does not have the current public cache layout") from exc


def _compiled_bytecode(source: Path) -> bytes:
    """Compile trusted allowed source without importing or executing its code.

    Parent pyc bodies are untrusted inputs even when their headers name an allowed
    source. Always emit a checked-hash pyc whose complete body comes from that source.
    """
    original = _read(source)
    try:
        code = compile(original, str(source), "exec", dont_inherit=True,
                       optimize=sys.flags.optimize)
    except (SyntaxError, ValueError, OverflowError) as exc:
        raise SeedError("An allowed source could not be compiled") from exc
    return (importlib.util.MAGIC_NUMBER + (3).to_bytes(4, "little")
            + importlib.util.source_hash(original) + marshal.dumps(code))


def _bytecode(data: bytes, source: Path) -> None:
    if data != _compiled_bytecode(source):
        raise SeedError("Bytecode is not fully bound to the allowed source")


def build_seed(project_root: Path, output_root: Path) -> Seed:
    """Snapshot only current managed stdlib and lock-matched installed dependency pyc.

    The caller supplies the main checkout (whose uv.lock is authoritative), and a
    unique output directory outside every case runtime. Existing parent cache paths
    select eligible sources; their code bodies are replaced by freshly compiled
    allowed source. No dependency module is imported or its attributes accessed.
    """
    project = _absolute(project_root)
    with _directory(project):
        pass
    lock_hash, stdlib, libraries, sources = _catalog(project)
    prefix = _cache_prefix(project)
    output = _target(output_root, project, (*stdlib, *libraries, prefix))

    entries = []
    payloads = []
    for directory, dirs, files in os.walk(prefix, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not (Path(directory) / d).is_symlink())
        for name in sorted(files):
            candidate = Path(directory) / name
            if candidate.suffix != ".pyc":
                continue
            try:
                source = _absolute(Path(importlib.util.source_from_cache(str(candidate))))
            except (ValueError, TypeError):
                continue
            classification = _classify(source, stdlib, libraries, sources)
            if classification is None:
                continue
            relative = _layout(source, prefix)
            if candidate != prefix / relative:
                continue  # A different optimization/cache tag is not the current layout.
            original_cache = _read(candidate)
            if len(original_cache) < 16 or original_cache[:4] != importlib.util.MAGIC_NUMBER:
                raise SeedError("The candidate cache is not current Python bytecode")
            data = _compiled_bytecode(source)
            kind, distribution = classification
            entries.append({"path": relative, "source": str(source), "source_kind": kind,
                            "distribution": distribution, "sha256": _digest(data), "size": len(data)})
            payloads.append((relative, data))
    if not entries:
        raise SeedError("No eligible managed dependency bytecode was found")
    manifest = {"format": _FORMAT, "project_root": str(project), "source_cache_root": str(prefix),
                "python": sys.version, "cache_tag": sys.implementation.cache_tag,
                "lock_sha256": lock_hash, "files": entries, "file_count": len(entries),
                "bytes": sum(entry["size"] for entry in entries)}
    encoded = _json(manifest)
    with _directory(output, create=True) as folder:
        if os.listdir(folder):
            raise SeedError("A seed output directory must be empty")
    for relative, data in payloads:
        _new_file(output / "cache" / relative, data)
    _new_file(output / "manifest.json", encoded)
    return Seed(output, _digest(encoded), project)


def copy_seed(seed: Seed, runtime_root: Path) -> dict:
    """Copy into one case boundary; add missing pyc and preserve identical pyc only.

    All manifest, payload, source allowlist, and existing destination checks happen
    before the first runtime write. This function never changes sys.pycache_prefix,
    environment variables, the runtime root, application state, or deadlines.
    """
    if not isinstance(seed, Seed) or not isinstance(seed.manifest_sha256, str) or not _HEX.fullmatch(seed.manifest_sha256):
        raise SeedError("A pinned Seed is required")
    project = _absolute(seed.project_root)
    stdlib, libraries = _roots(project)
    prefix = _cache_prefix(project)
    seed_root = _target(seed.root, project, (*stdlib, *libraries, prefix))
    encoded = _read(seed_root / "manifest.json")
    if _digest(encoded) != seed.manifest_sha256:
        raise SeedError("The seed manifest digest changed")
    try:
        manifest = json.loads(encoded)
    except (ValueError, UnicodeError) as exc:
        raise SeedError("The seed manifest is invalid") from exc
    if not isinstance(manifest, dict) or set(manifest) != _MANIFEST_KEYS:
        raise SeedError("The seed manifest schema is invalid")
    if manifest["project_root"] != str(project):
        raise SeedError("The seed project identity changed")
    lock_hash, stdlib, libraries, sources = _catalog(project)
    if (type(manifest["format"]) is not int or manifest["format"] != _FORMAT
            or manifest["python"] != sys.version
            or manifest["cache_tag"] != sys.implementation.cache_tag
            or manifest["lock_sha256"] != lock_hash):
        raise SeedError("The seed interpreter or project lock identity changed")
    original_prefix = _absolute(manifest["source_cache_root"])
    if not _inside(original_prefix, project) or original_prefix == project:
        raise SeedError("The seed parent cache identity is invalid")
    with _directory(original_prefix):
        pass
    protected = (*stdlib, *libraries, prefix, original_prefix, seed_root)
    runtime = _target(runtime_root, project, protected)
    cache = runtime / _CACHE
    _target(cache, project, protected)
    entries = manifest["files"]
    if (not isinstance(entries, list) or not entries
            or type(manifest["file_count"]) is not int or manifest["file_count"] != len(entries)
            or type(manifest["bytes"]) is not int or manifest["bytes"] < 0):
        raise SeedError("The seed manifest totals are invalid")
    payloads = []
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != _FILE_KEYS:
            raise SeedError("A seed file schema is invalid")
        relative = _relative(entry["path"])
        if relative in seen:
            raise SeedError("Duplicate cache paths are not allowed")
        seen.add(relative)
        source = _absolute(entry["source"])
        classification = _classify(source, stdlib, libraries, sources)
        if (classification is None or classification != (entry["source_kind"], entry["distribution"])
                or _layout(source, prefix) != relative
                or type(entry["size"]) is not int or entry["size"] < 16
                or not isinstance(entry["sha256"], str) or not _HEX.fullmatch(entry["sha256"])):
            raise SeedError("A seed file is not an allowed current dependency cache")
        data = _read(seed_root / "cache" / relative)
        if len(data) != entry["size"] or _digest(data) != entry["sha256"]:
            raise SeedError("A seed bytecode payload changed")
        _bytecode(data, source)
        destination = cache / relative
        _target(destination.parent, project, protected)
        if destination.exists() or destination.is_symlink():
            if _read(destination) != data:
                raise SeedError("An existing different cache file cannot be overwritten")
        payloads.append((destination, data))
    if sum(len(data) for _, data in payloads) != manifest["bytes"]:
        raise SeedError("The seed byte count is invalid")
    copied = sum(_new_file(path, data) for path, data in payloads)
    return {**manifest, "manifest_sha256": seed.manifest_sha256, "cache_root": str(cache),
            "copied": copied, "preserved": len(entries) - copied}

"""Validate the complete managed path set before creating runtime files."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

from .errors import HubError


def _path_error() -> HubError:
    return HubError("unsafe_path", "Managed path is not safe.", 400)


EXTRA_PATH = ("/opt/homebrew/bin", "/usr/local/bin", "~/.local/bin")  # missing from the PATH of a backend the window starts


def search_path() -> str:
    """Where commands of MCP servers and Tools are looked up, and the PATH they run with."""
    parts = os.environ.get("PATH", os.defpath).split(os.pathsep)
    return os.pathsep.join(dict.fromkeys(parts + [os.path.expanduser(item) for item in EXTRA_PATH]))


@dataclass(frozen=True)
class RuntimePaths:
    root: Path
    data: Path

    @classmethod
    def from_data_dir(cls, data_dir: Path) -> RuntimePaths:
        boundary = os.environ.get("SUPERME_WORKSPACE_ROOT")
        if not boundary:
            raise HubError("workspace_required", "Workspace boundary is required.", 400)
        try:
            root = Path(boundary)
            data = Path(data_dir)
            if not root.is_absolute() or not data.is_absolute():
                raise _path_error()
            root = root.resolve(strict=True)
            if not root.is_dir():
                raise _path_error()
            # Retain lexical paths so a runtime-file symlink cannot disappear
            # from validation as a result of resolving it here.
            data = Path(os.path.abspath(data))
            paths = cls(root, data)
            paths.validate()
            return paths
        except (OSError, RuntimeError, ValueError):
            raise _path_error() from None

    @property
    def config(self) -> Path:
        return self.data / "config" / "settings.yaml"

    @property
    def database(self) -> Path:
        return self.data / "state" / "superme.sqlite"

    @property
    def log(self) -> Path:
        return self.data / "logs" / "hub.jsonl"

    @property
    def lock(self) -> Path:
        return self.data / "instance.lock"

    @property
    def server(self) -> Path:
        return self.data / "server.json"

    @property
    def shared_token(self) -> Path:
        """The one token earlier versions put into every client's configuration; removed at start, valid nowhere."""
        return self.data / "config" / "token"

    @property
    def admin_token(self) -> Path:
        """The token of the web UI and the window; it opens /api only and is never exported."""
        return self.data / "config" / "admin-token"

    def check(self, path: Path, *, directory: bool = False) -> None:
        try:
            if not path.is_absolute() or not path.is_relative_to(self.root):
                raise _path_error()
            if not path.resolve().is_relative_to(self.root):
                raise _path_error()
            # Reject symlinks in every managed component. This also keeps
            # directory creation from traversing a mutable alias.
            relative = path.relative_to(self.root)
            current = self.root
            for part in relative.parts:
                current = current / part
                if current.is_symlink():
                    raise _path_error()
            try:
                info = path.lstat()
            except FileNotFoundError:
                # SQLite journals may disappear at commit. Absence is also
                # valid before managed creation; do not race exists() + stat().
                return
            if directory:
                if not stat.S_ISDIR(info.st_mode):
                    raise _path_error()
            elif info.st_nlink == 0:
                return  # a SQLite journal unlinked between lookup and stat (seen ~1 in 1000 under load) is gone, not a link
            elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise _path_error()
        except (OSError, RuntimeError, ValueError):
            raise _path_error() from None

    def validate(self) -> None:
        for path in (self.data, self.data / "config", self.data / "state", self.data / "logs"):
            self.check(path, directory=True)
        files = [self.config, self.database, self.lock, self.log, self.server, self.shared_token, self.admin_token]
        files.extend(Path(str(self.database) + suffix) for suffix in ("-wal", "-shm", "-journal"))
        files.extend(Path(str(self.log) + f".{index}") for index in range(1, 4))
        # Include unexpected old rotation names, without following directories.
        if self.log.parent.is_dir():
            files.extend(self.log.parent.glob("hub.jsonl.*"))
        for path in files:
            self.check(path)

    def prepare(self) -> None:
        self.validate()
        try:
            for path in (self.data, self.data / "config", self.data / "state", self.data / "logs"):
                path.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.validate()
        except OSError:
            raise _path_error() from None

    def open_file(self, path: Path, flags: int, mode: int = 0o600) -> int:
        self.check(path)
        try:
            fd = os.open(path, flags | os.O_NOFOLLOW | os.O_CLOEXEC, mode)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                os.close(fd)
                raise _path_error()
            return fd
        except OSError:
            raise _path_error() from None

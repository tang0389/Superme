"""An OS-held lock remains valid regardless of lock-file contents."""

from __future__ import annotations

import errno
import fcntl
import os

from .errors import HubError
from .paths import RuntimePaths


class InstanceLock:
    def __init__(self, paths: RuntimePaths):
        self.paths = paths
        self._fd: int | None = None

    def acquire(self) -> None:
        if self._fd is not None:
            return
        fd = self.paths.open_file(self.paths.lock, os.O_RDWR | os.O_CREAT)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(fd)
            if exc.errno in (errno.EACCES, errno.EAGAIN):
                raise HubError("instance_locked", "Data directory is already in use.", 409) from None
            raise HubError("lock_error", "Instance lock could not be acquired.", 500) from None
        self._fd = fd

    def close(self) -> None:
        fd, self._fd = self._fd, None
        if fd is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

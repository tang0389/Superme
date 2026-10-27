"""Record one SDK-owned POSIX process group, then exec with stdio unchanged."""

import json
import os
import sys


def main():
    marker, nonce, command, *args = sys.argv[1:]
    pid = os.getpid()
    pgid = os.getpgrp()
    if pid != pgid or pgid <= 1:
        return 1
    fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump({"pid": pid, "pgid": pgid, "nonce": nonce}, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.execvpe(command, [command, *args], os.environ)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        # Neither executable arguments nor OS exception text belong on stderr.
        sys.exit(1)

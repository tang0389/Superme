"""Run one loopback management server in the supervisor-managed environment."""

from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path
import signal
import sys
import threading
from types import FrameType

import uvicorn

from subergar.app import create_app
from subergar.core.errors import HubError
from subergar.interfaces.http.boundary import diagnostic_fields, safe_log


def _port(value: str) -> int:
    try:
        port = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("port must be an integer from 1 to 65535") from None
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be an integer from 1 to 65535")
    return port


class _ShutdownSignals:
    """Keep graceful CLI termination active until the runtime has closed."""

    def __init__(self):
        self.requested = False
        self.server: uvicorn.Server | None = None
        self._previous = {}

    def _request(self, signum: int, frame: FrameType | None) -> None:
        self.requested = True
        if self.server is not None:
            self.server.should_exit = True

    def __enter__(self):
        if threading.current_thread() is threading.main_thread():
            for signum in (signal.SIGINT, signal.SIGTERM):
                self._previous[signum] = signal.signal(signum, self._request)
        return self

    def __exit__(self, exc_type, exc, traceback):
        for signum, previous in self._previous.items():
            signal.signal(signum, previous)


async def _serve(app, port_override: int | None) -> None:
    app.state.listen_port_override = port_override
    # Uvicorn 0.54 replays captured signals before serve() returns. The outer
    # signal scope receives that replay and stays active through runtime.close;
    # otherwise default SIGTERM termination skips the lifespan cleanup below.
    with _ShutdownSignals() as shutdown:
        # Configuration is loaded under the runtime's lock before selecting the
        # listener. The explicit context also releases the lock on bind failure.
        async with app.router.lifespan_context(app):
            settings = app.state.runtime.settings
            config = uvicorn.Config(
                app,
                host=settings.host,
                port=settings.port if port_override is None else port_override,
                workers=1,
                reload=False,
                lifespan="off",
                proxy_headers=False,
                access_log=False,
                server_header=False,
                log_level=settings.log_level.lower(),
                # Runtime JSONL diagnostics are the sole request/error sink.
                # Default logs can contain raw targets or exception messages.
                log_config={
                    "version": 1,
                    "disable_existing_loggers": False,
                    "handlers": {"discard": {"class": "logging.NullHandler"}},
                    "loggers": {
                        name: {"handlers": ["discard"], "propagate": False}
                        for name in ("uvicorn", "uvicorn.error", "uvicorn.access")
                    },
                },
            )
            server = uvicorn.Server(config)
            shutdown.server = server
            # A signal received while start() ran in the thread pool must close
            # the runtime without proceeding to bind a new listener.
            if shutdown.requested:
                return
            try:
                await server.serve()
            except (Exception, SystemExit) as exc:
                await safe_log(app.state.runtime, "startup_failed", **diagnostic_fields(exc))
                raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=os.environ.get("SUBERGAR_DATA_DIR"))
    parser.add_argument("--port", type=_port, default=None, help="override the port for this run")
    args = parser.parse_args(argv)
    if args.data_dir is None:
        parser.error("--data-dir or SUBERGAR_DATA_DIR is required")
    try:
        # Keep symlink validation in the core path guard; only make a relative
        # CLI spelling absolute against the selected worktree's current cwd.
        app = create_app(Path(args.data_dir).absolute())
        asyncio.run(_serve(app, args.port))
    except KeyboardInterrupt:
        return 130
    except HubError as exc:
        print(f"Subergar could not start ({exc.code}).", file=sys.stderr)
        return 1
    except (Exception, SystemExit):
        print("Subergar could not start (startup_failed).", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

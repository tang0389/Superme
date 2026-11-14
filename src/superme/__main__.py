"""Run one loopback management server in the supervisor-managed environment."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import signal
import sys
import threading
from types import FrameType

import uvicorn

from superme.app import create_app
from superme.core import backup
from superme.core.errors import HubError
from superme.interfaces.http.boundary import diagnostic_fields, safe_log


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


def _write_server_file(paths, host: str, port: int, instance_id: str) -> None:
    """Tell the window where this backend listens; `/health` remains the source of truth."""
    authority = f"[{host}]" if ":" in host else host
    text = json.dumps({"url": f"http://{authority}:{port}", "pid": os.getpid(), "instance_id": instance_id})
    fd = paths.open_file(paths.server, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(text)


def _remove_server_file(paths) -> None:
    try:
        os.unlink(paths.server)
    except OSError:
        pass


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
            runtime = app.state.runtime
            _write_server_file(runtime.paths, config.host, config.port, runtime.instance_id)
            app.state.stop_server = lambda: setattr(server, "should_exit", True)
            try:
                await server.serve()
            except (Exception, SystemExit) as exc:
                await safe_log(app.state.runtime, "startup_failed", **diagnostic_fields(exc))
                raise
            finally:
                _remove_server_file(runtime.paths)


def _explain(data_dir: Path, query: str, scope: str | None, tags: list[str], include_superseded: bool) -> int:
    """P11 debugging: ask the running backend how recall ranks entries for a question, and print it."""
    import urllib.error
    import urllib.request

    try:
        url = json.loads((data_dir / "server.json").read_text(encoding="utf-8"))["url"]
        token = (data_dir / "config" / "token").read_text(encoding="utf-8").strip()
    except (OSError, ValueError, KeyError, TypeError):
        print(f"Superme is not running on {data_dir}.", file=sys.stderr)
        return 1
    body = {"query": query, "scope": scope, "tags": tags or None, "include_superseded": include_superseded}
    request = urllib.request.Request(url + "/api/v1/memory/retrieval/explain", data=json.dumps(body).encode(), method="POST",
                                     headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None  # the token goes to the loopback URL in server.json and nowhere else

    # No proxy from the environment (http_proxy would receive the token) and no redirects.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
    try:
        with opener.open(request, timeout=30) as response:
            result = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        try:
            print(f"Refused: {json.loads(exc.read())['error']['message']}", file=sys.stderr)
        except (ValueError, KeyError, TypeError):
            print(f"Refused: HTTP {exc.code}", file=sys.stderr)
        return 1
    except (OSError, ValueError):
        print(f"Superme is not running on {data_dir}.", file=sys.stderr)
        return 1

    def lane(value, key=None):
        if not value:
            return "-"
        return f"#{value['rank']}" + (f" {value[key]:.3f}" if key and value.get(key) is not None else "")

    print(f"semantic search: {'used' if result['semantic'] else 'not used'}; rerank: {'used' if result['rerank'] else 'not used'}")
    print(f"{'final':>7}  {'fused':>7}  {'recency':>7}  {'keyword':>8}  {'semantic':>12}  {'rerank':>7}  title")
    for item in result["items"]:
        rerank = f"{item['rerank']:.3f}" if item["rerank"] is not None else "-"
        print(f"{item['final']:7.4f}  {item['fused']:7.4f}  {item['recency']:7.3f}  {lane(item['keyword']):>8}  "
              f"{lane(item['semantic'], 'similarity'):>12}  {rerank:>7}  {item['title']} [{item['scope']}]")
    if not result["items"]:
        print("(no entries)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=os.environ.get("SUPERME_DATA_DIR"))
    parser.add_argument("--port", type=_port, default=None, help="override the port for this run")
    parser.add_argument("--ui-dir", type=Path, default=os.environ.get("SUPERME_UI_DIR") or None,
                        help="serve the built Web UI from this directory (default: SUPERME_UI_DIR)")
    parser.add_argument("--restore", type=Path, default=None, metavar="FILE",
                        help="restore a backup ZIP or a .bak copy into --data-dir while Superme is stopped, then exit")
    parser.add_argument("--explain", default=None, metavar="QUESTION",
                        help="debugging: show how the running backend's memory recall ranks entries, then exit")
    parser.add_argument("--scope", default=None, help="with --explain: only this scope")
    parser.add_argument("--tag", action="append", default=[], help="with --explain: entries with this tag (repeatable)")
    parser.add_argument("--include-superseded", action="store_true", help="with --explain: also superseded entries")
    args = parser.parse_args(argv)
    if args.data_dir is None:
        parser.error("--data-dir or SUPERME_DATA_DIR is required")
    if args.explain is not None:
        return _explain(Path(args.data_dir).absolute(), args.explain, args.scope, args.tag, args.include_superseded)
    if args.restore is not None:
        try:
            print(backup.restore(Path(args.data_dir).absolute(), Path(args.restore)))
        except backup.RestoreError as exc:
            print(f"Restore refused: {exc}", file=sys.stderr)
            return exc.code
        except HubError as exc:
            print(f"Restore refused ({exc.code}).", file=sys.stderr)
            return 1
        return 0
    try:
        applied = backup.apply_pending(Path(args.data_dir).absolute())  # P18c: a restore chosen in Settings
        if applied:
            print(applied)
    except backup.RestoreError as exc:
        print(f"Restore refused: {exc}", file=sys.stderr)
    except Exception:  # the start goes on with the current data
        print("Restore failed; the current data was kept.", file=sys.stderr)
    try:
        # Keep symlink validation in the core path guard; only make a relative
        # CLI spelling absolute against the selected worktree's current cwd.
        app = create_app(Path(args.data_dir).absolute(),
                         ui_dir=Path(args.ui_dir).absolute() if args.ui_dir else None)
        asyncio.run(_serve(app, args.port))
        if getattr(app.state, "restart", False):  # P18c: same command line and environment, same process
            sys.stdout.flush(); sys.stderr.flush()
            os.execv(sys.executable, sys.orig_argv)
    except KeyboardInterrupt:
        return 130
    except HubError as exc:
        print(f"Superme could not start ({exc.code}).", file=sys.stderr)
        return 1
    except (Exception, SystemExit):
        print("Superme could not start (startup_failed).", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

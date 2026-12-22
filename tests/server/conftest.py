"""Contract-only fixtures. Every writable path stays inside the real project."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[2].resolve()
WORKTREE = Path(__file__).resolve().parents[2]


def inside_project(path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(PROJECT_ROOT):
        raise AssertionError(f"P1b test path is outside the project: {resolved}")
    return resolved


def pytest_configure(config):
    # pytest's system temporary directory is deliberately never used.
    if config.option.basetemp is None:
        config.option.basetemp = str(
            WORKTREE / "tests/server/.artifacts" / f"pytest-{uuid4().hex}"
        )
    inside_project(Path(config.option.basetemp))
    config.addinivalue_line(
        "markers", "loopback: real local TCP; requires supervisor-approved execution"
    )


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    inside_project(tmp_path)
    boundary = tmp_path / "boundary"
    boundary.mkdir()
    temp = boundary / "temp"
    temp.mkdir()
    monkeypatch.setenv("SUPERME_WORKSPACE_ROOT", str(boundary))
    for key in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(key, str(temp))
    return boundary


@pytest.fixture
def data_dir(sandbox):
    return sandbox / "data"


@pytest.fixture
def runtime_class():
    # Import only during execution, after the independent tests are frozen.
    from superme.core.runtime import HubRuntime

    return HubRuntime


@pytest.fixture
def hub_error():
    from superme.core.errors import HubError

    return HubError


@pytest.fixture
def app_factory():
    from superme.app import create_app

    apps = []

    def factory(path):
        app = create_app(data_dir=inside_project(path), require_token=False, enable_new_clients=True)
        apps.append(app)
        return app

    yield factory
    for app in reversed(apps):
        app.state.runtime.close()


@pytest.fixture
def client(app_factory, data_dir):
    from fastapi.testclient import TestClient

    app = app_factory(data_dir)
    with TestClient(
        app, base_url="http://127.0.0.1:8766", raise_server_exceptions=False
    ) as active:
        yield active


@pytest.fixture
def runtime(runtime_class, data_dir):
    hub = runtime_class(data_dir)
    try:
        hub.start()
        yield hub
    finally:
        hub.close()


CHILD_RUNTIME = r'''
import json
from pathlib import Path
import sys
from superme.core.runtime import HubRuntime

hub = None
try:
    hub = HubRuntime(Path(sys.argv[1]))
    hub.start()
    print(json.dumps({"started": True, "instance_id": hub.instance_id}), flush=True)
    if sys.argv[2] == "hold":
        sys.stdin.readline()
except Exception as exc:
    print(json.dumps({"started": False, "code": getattr(exc, "code", None),
                      "exception_type": type(exc).__name__}), flush=True)
    sys.exit(2)
finally:
    if hub is not None:
        hub.close()
'''


class ManagedChild:
    def __init__(self, args, directory):
        directory = inside_project(directory)
        directory.mkdir(parents=True, exist_ok=True)
        self.output = directory / "stdout.jsonl"
        self.errors = directory / "stderr.txt"
        self._out = self.output.open("w", encoding="utf-8")
        self._err = self.errors.open("w", encoding="utf-8")
        self.process = subprocess.Popen(
            args,
            cwd=WORKTREE,
            env=os.environ.copy(),
            stdin=subprocess.PIPE,
            stdout=self._out,
            stderr=self._err,
            text=True,
        )

    def first_json(self, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            lines = self.output.read_text(encoding="utf-8").splitlines()
            if lines:
                return json.loads(lines[0])
            if self.process.poll() is not None:
                pytest.fail(
                    "Child exited without a result: "
                    + self.errors.read_text(encoding="utf-8")[-2000:]
                )
            time.sleep(0.05)
        pytest.fail("Runtime child did not report startup within 30 seconds")

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        if self.process.stdin:
            self.process.stdin.close()
        self._out.close()
        self._err.close()


@pytest.fixture
def children(sandbox):
    active = []

    def spawn(args):
        child = ManagedChild(args, sandbox / "children" / str(len(active)))
        active.append(child)
        return child

    yield spawn
    for child in reversed(active):
        child.close()


@pytest.fixture
def runtime_child(children):
    def spawn(path, mode="once"):
        return children(
            [sys.executable, "-c", CHILD_RUNTIME, str(inside_project(path)), mode]
        )

    return spawn

from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

from .conftest import PROJECT_ROOT, WORKTREE
from .helpers import DEFAULT_SETTINGS, log_records, settings_file


RUNNER = PROJECT_ROOT / "scripts/backend.py"


def runner_command(*command, cwd=WORKTREE):
    return [
        sys.executable, str(RUNNER), "--scope", "p1b-tests-runner", "--cwd", str(cwd),
        "run", *command,
    ]


def test_root_runner_executes_managed_venv_and_project_temporary_paths(sandbox):
    script = (
        "import json,os,sys,fastapi; "
        "print(json.dumps({'prefix':sys.prefix,'fastapi':fastapi.__version__,"
        "'temp':{k:os.environ.get(k) for k in ('TMPDIR','TEMP','TMP')}}))"
    )
    result = subprocess.run(
        runner_command("python", "-c", script), cwd=WORKTREE,
        capture_output=True, text=True, timeout=40, check=False,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert Path(payload["prefix"]).resolve() == (PROJECT_ROOT / ".local/p0/venv").resolve()
    assert isinstance(payload["fastapi"], str) and payload["fastapi"]
    for path in payload["temp"].values():
        if path is not None:
            assert Path(path).resolve().is_relative_to(PROJECT_ROOT)
    assert payload["temp"]["TMPDIR"]


def test_runner_rejects_invalid_cwd_before_child_execution(sandbox):
    marker = sandbox / "child_must_not_run"
    invalid_cwd = sandbox / "not_a_registered_worktree"
    invalid_cwd.mkdir()
    script = f"from pathlib import Path; Path({str(marker)!r}).write_text('executed')"
    result = subprocess.run(
        runner_command("python", "-c", script, cwd=invalid_cwd), cwd=WORKTREE,
        capture_output=True, text=True, timeout=15, check=False,
    )
    assert result.returncode != 0
    assert not marker.exists()


def test_startup_does_not_import_p0_mem0_or_qdrant(children, data_dir):
    script = r'''
import json
from pathlib import Path
import sys
from subergar.app import create_app
app = create_app(Path(sys.argv[1]))
try:
    app.state.runtime.start()
    forbidden = sorted(name for name in sys.modules if name.split('.')[0] in
                       {'p0', 'mem0', 'qdrant_client'})  # keyring is a P3 dependency
    print(json.dumps({'forbidden_imports': forbidden}), flush=True)
finally:
    app.state.runtime.close()
'''
    child = children([sys.executable, "-c", script, str(data_dir)])
    assert child.first_json() == {"forbidden_imports": []}
    assert child.process.wait(timeout=8) == 0


def local_http(opener, base, path, *, payload=None, token=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {} if data is None else {"Content-Type": "application/json"}
    if token:  # P8b: /api/* requires the data directory's access token
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(base + path, data=data, headers=headers)
    with opener.open(request, timeout=2) as response:
        return response.status, json.load(response), dict(response.headers)


@pytest.mark.loopback
@pytest.mark.skipif(
    os.environ.get("SUBERGAR_P1B_LOOPBACK") != "1",
    reason="Supervisor must enable real loopback execution with SUBERGAR_P1B_LOOPBACK=1",
)
def test_real_uvicorn_cli_start_stop_restart_and_port_override(data_dir, children):
    # Bind only an ephemeral local port; never touch the P0 or default service ports.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    settings_path = settings_file(data_dir, DEFAULT_SETTINGS)
    original = settings_path.read_bytes()
    base = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def start():
        child = children([
            sys.executable, "-m", "subergar", "--data-dir", str(data_dir), "--port", str(port),
        ])
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if child.process.poll() is not None:
                pytest.fail("CLI exited during startup: " + child.errors.read_text()[-2000:])
            try:
                status, ready, _ = local_http(opener, base, "/ready")
            except (OSError, urllib.error.URLError):
                time.sleep(0.05)
                continue
            if status == 200:
                assert ready["status"] == "ready"
                return child, ready
        pytest.fail("CLI did not become ready on the selected loopback port")

    first, ready = start()
    token = (data_dir / "config/token").read_text(encoding="utf-8").strip()
    status, item, headers = local_http(
        opener, base, "/api/v1/resources",
        payload={"type": "api", "name": "TCP durable fixture", "capabilities": ["embed"]}, token=token,
    )
    assert status == 201
    assert any(key.lower() == "x-request-id" for key in headers)
    first.process.terminate()
    assert first.process.wait(timeout=10) == 0
    _, records = log_records(data_dir)
    assert any(
        record.get("event") == "runtime_stopped"
        and record.get("instance_id") == ready["instance_id"]
        for record in records
    ), "The first SIGTERM shutdown must finish runtime cleanup and log its instance"
    assert settings_path.read_bytes() == original
    second, restarted = start()
    assert restarted["instance_id"] != ready["instance_id"]
    status, found, _ = local_http(opener, base, f"/api/v1/resources/{item['id']}", token=token)
    assert status == 200
    assert found == item
    second.process.terminate()
    assert second.process.wait(timeout=10) == 0
    _, records = log_records(data_dir)
    assert any(
        record.get("event") == "runtime_stopped"
        and record.get("instance_id") == restarted["instance_id"]
        for record in records
    ), "The restarted SIGTERM shutdown must also finish runtime cleanup"
    assert settings_path.read_bytes() == original

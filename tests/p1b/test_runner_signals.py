"""A signal sent only to our runner must not orphan its owned runtime child."""

from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import pytest

from .conftest import PROJECT_ROOT, WORKTREE
from .helpers import log_records


CONTROLLED_RUNTIME_CHILD = r'''
import json
import os
from pathlib import Path
import signal
import sys
import threading

# Record ownership before importing or starting the runtime, for finally cleanup.
Path(sys.argv[2]).write_text(str(os.getpid()), encoding="utf-8")
from subergar.core.runtime import HubRuntime

stop = threading.Event()
def request_stop(signum, frame):
    stop.set()
signal.signal(signal.SIGTERM, request_stop)
signal.signal(signal.SIGINT, request_stop)
hub = HubRuntime(Path(sys.argv[1]))
try:
    hub.start()
    print(json.dumps({"started": True, "pid": os.getpid(),
                      "instance_id": hub.instance_id}), flush=True)
    while not stop.wait(0.1):
        pass
finally:
    hub.close()
print(json.dumps({"finished": True, "pid": os.getpid()}), flush=True)
'''


def process_is_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def wait_for_owned_child_exit(pid, timeout):
    deadline = time.monotonic() + timeout
    while process_is_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    return not process_is_alive(pid)


def cleanup_owned_child(pid):
    if pid is None or not process_is_alive(pid):
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    if wait_for_owned_child_exit(pid, 5):
        return
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    wait_for_owned_child_exit(pid, 3)


@pytest.mark.parametrize("stop_signal", [signal.SIGTERM, signal.SIGINT], ids=["sigterm", "sigint"])
def test_runner_signal_cleans_up_its_runtime_child_without_socket(
    children, sandbox, data_dir, runtime_class, stop_signal
):
    pid_file = sandbox / "owned_child.pid"
    runner = children([
        sys.executable, str(PROJECT_ROOT / "scripts/backend.py"),
        "--scope", f"p1b-tests-runner-{stop_signal.name.lower()}",
        "--cwd", str(WORKTREE), "run", "python", "-c", CONTROLLED_RUNTIME_CHILD,
        str(data_dir), str(pid_file),
    ])
    owned_pid = None
    successor = None
    try:
        ready = runner.first_json()
        assert ready["started"] is True
        owned_pid = ready["pid"]
        assert type(owned_pid) is int and owned_pid > 1
        assert owned_pid != os.getpid()
        assert owned_pid != runner.process.pid
        assert int(pid_file.read_text(encoding="utf-8")) == owned_pid

        # Send only to the runner PID, never a process group or the child itself.
        runner.process.send_signal(stop_signal)
        try:
            runner_exit = runner.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            runner_exit = None
        child_exited = wait_for_owned_child_exit(owned_pid, 3)
        child_messages = [
            json.loads(line) for line in runner.output.read_text(encoding="utf-8").splitlines()
        ]
        _, records = log_records(data_dir)
        stopped = any(
            record.get("event") == "runtime_stopped"
            and record.get("instance_id") == ready["instance_id"]
            for record in records
        )
        successor = runtime_class(data_dir)
        lock_error = None
        try:
            successor.start()
        except Exception as error:
            lock_error = {"type": type(error).__name__, "code": getattr(error, "code", None)}
        observation = {
            "signal": stop_signal.name,
            "runner_exit": runner_exit,
            "child_pid": owned_pid,
            "child_exited": child_exited,
            "child_finished": any(
                message.get("finished") is True and message.get("pid") == owned_pid
                for message in child_messages
            ),
            "runtime_stopped": stopped,
            "lock_reacquired": successor.started,
            "lock_error": lock_error,
        }
        # Preserve observations before test-finally cleanup can close the orphan.
        (sandbox / "runner_signal_observation.json").write_text(
            json.dumps(observation, indent=2), encoding="utf-8"
        )
        assert runner_exit is not None, observation
        assert child_exited, observation
        assert observation["child_finished"], observation
        assert stopped, observation
        assert successor.started, observation
    finally:
        if successor is not None:
            successor.close()
        if owned_pid is None and pid_file.exists():
            owned_pid = int(pid_file.read_text(encoding="utf-8"))
        # These are only the runner and PID announced by this test's own script.
        cleanup_owned_child(owned_pid)
        runner.close()

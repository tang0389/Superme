"""Contract §4: one process per call; print stays out of the result; an exception is a short tool error; long results are cut;
the 60 s timeout kills the whole process group; hub.jsonl keeps only tool name, duration and status."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
import json
import os
import re
import signal
import time

import pytest

from .conftest import Gateway, add, gone, hub_log, source, succeed

SHAPING = '''
import sys

def noisy(word: str):
    print('PRINT_SENTINEL_P10 to stdout')
    print('PRINT_SENTINEL_P10 to stderr', file=sys.stderr)
    return 'formatted ' + word

def broken(word: str):
    raise ValueError('EXC_SENTINEL_P10 ' + word * 400)

def huge():
    return 'x' * (300 * 1024)

def forks():
    import os, time
    if os.fork() == 0:  # a child forked without exec keeps the result pipe open
        time.sleep(600)
        os._exit(0)
    return 'parent done'
'''
HANG = '''
import json, os, subprocess, sys, time

def hang(record: str):
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])
    with open(record, 'w') as handle:
        json.dump({'tool': os.getpid(), 'child': child.pid}, handle)
    time.sleep(600)
'''


def test_print_stays_out_errors_are_short_long_results_are_cut_and_the_log_has_no_content(start, sandbox, data_dir):
    file = source(sandbox, 'shaping.py', SHAPING)
    with start() as active:
        for function in ('noisy', 'broken', 'huge', 'forks'):
            succeed(active, add(active, file, function, f'p10 {function}', f'P10 {function} fixture'))
        gateway = Gateway(active)
        names = {function: gateway.named(f'P10 {function} fixture') for function in ('noisy', 'broken', 'huge', 'forks')}
        started = time.monotonic()  # follow-up fix (user 2026-11-06): the result comes back when the function returns
        assert gateway.call(names['forks']) == (False, 'parent done') and time.monotonic() - started < 10
        assert gateway.call(names['noisy'], {'word': 'ARG_SENTINEL_P10'}) == (False, 'formatted ARG_SENTINEL_P10')
        error, text = gateway.call(names['broken'], {'word': 'ARG_SENTINEL_P10'})
        assert error and text.startswith('ValueError: EXC_SENTINEL_P10 ARG_SENTINEL_P10'), text[:200]
        assert len(text.encode()) <= 4096 and 'Traceback' not in text and 'shaping.py' not in text  # no stack
        error, text = gateway.call(names['huge'])
        kept = len(text) - len(text.lstrip('x'))
        assert not error and 90 * 1024 <= kept <= 100 * 1024 and re.search('truncat', text[kept:], re.I), (kept, text[kept:])
        assert 'PRINT_SENTINEL_P10' not in ''.join(gateway.texts)
    log = hub_log(data_dir)
    calls = [line for line in log.splitlines() if 'tool_call' in line]
    assert all(any(name in line for line in calls) for name in names.values()), calls
    for marker in ('ARG_SENTINEL_P10', 'PRINT_SENTINEL_P10', 'EXC_SENTINEL_P10', 'x' * 64):
        assert marker not in log, marker  # §4: no arguments, output or exception message in the log


@pytest.mark.slow
def test_call_timeout_kills_the_whole_process_group_including_a_child_the_function_started(start, sandbox):
    """Waits out the real 60 s call timeout: the contract offers no shorter public seam, so this is the one slow case."""
    file = source(sandbox, 'hang.py', HANG)
    record = sandbox / 'fixture/pids.json'
    with start() as active:
        succeed(active, add(active, file, 'hang', 'p10 hang', 'P10 hang fixture'))
        gateway = Gateway(active)
        name = gateway.named('P10 hang fixture')
        began = time.monotonic()
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(gateway.call, name, {'record': str(record)})
            try:
                error, text = pending.result(timeout=120)
            finally:
                pids = json.loads(record.read_text()) if record.exists() else {}
                leftover = [pid for pid in pids.values() if not gone(pid, timeout=5)]
                for pid in leftover:  # never leave a fixture process behind, whatever the outcome
                    with suppress(ProcessLookupError):
                        os.kill(pid, signal.SIGKILL)
        elapsed = time.monotonic() - began
        assert error and 'Traceback' not in text, text
        assert 55 <= elapsed <= 80, elapsed
        assert set(pids) == {'tool', 'child'} and leftover == [], (pids, leftover)  # the function's own child died with it

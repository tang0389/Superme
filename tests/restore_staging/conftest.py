"""The in-process app, sandbox, populated backend and backup helpers (tests/backup_restore/conftest.py) and the daily-copy helpers; every path
stays in the runner's basetemp and the keyring stays the runner's null backend. Embedded backends only stage; next_start is the
start-up step `python -m superme` runs before it starts the backend, through the public entry the implementation exposes."""
from __future__ import annotations

from contextlib import closing
import shutil
import sqlite3

from backup_restore.conftest import FOLDERS, MEMORY, data_dir, inside, listings, populated, rebuild, sandbox, start, take_backup, tree  # noqa: F401
from daily_backup.conftest import NAME, copies, today, todays  # noqa: F401

RESTORE, STORAGE = '/api/v1/backup/restore', '/api/v1/storage'
SKIP = ('logs/', 'clients/', 'restore-pending', 'restore-result.json')  # the log records requests; clients/ is rebuilt off the loop after a skill import
STAGED = {'restarting': False}  # embedded, so it only stages

def pending(data_dir):
    return data_dir / 'restore-pending'

def unstage(data_dir):  # the next choice starts from nothing staged, whatever restore-pending's layout is
    path = pending(data_dir)
    shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)

def upload(active, data, name):
    return active.post(RESTORE, content=data, headers={'Content-Type': 'application/octet-stream', 'X-Filename': name})

def user_version(path, bump):
    with closing(sqlite3.connect(path)) as db:
        db.execute(f"PRAGMA user_version = {db.execute('PRAGMA user_version').fetchone()[0] + bump}")

def next_start(data_dir):
    """superme.core.backup.apply_pending, which `python -m superme` (__main__.main) runs before create_app. Returns what
    main prints on success, or the refusal main writes to standard error before it starts the backend as usual."""
    from superme.core.backup import RestoreError, apply_pending
    try:
        return apply_pending(inside(data_dir))
    except RestoreError as refusal:
        return refusal

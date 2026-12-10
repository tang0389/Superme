"""P18b: P9's in-process app, sandbox, populated backend and restore CLI (tests/p9/conftest.py); every path stays in the runner's basetemp and
the keyring stays the runner's null backend. Checks run through backend starts on the real clock; the next hourly check is backup.daily."""
from __future__ import annotations

from contextlib import closing
from datetime import date
import sqlite3
import time

from p9.conftest import BODY, FOLDERS, MEMORY, PROJECT, data_dir, listings, populated, restore, sandbox, start, tree  # noqa: F401

NAME = 'superme-backup-'  # P18d: the daily backup is a ZIP in backups/daily (it was a bare copy next to the database)

def today():
    return NAME + date.today().strftime('%Y%m%d') + '.zip'  # §2: the local date

def daily(path):  # callers written for P18b pass the state folder
    return path.parent / 'backups' / 'daily' if path.name == 'state' else path

def copies(path):
    folder = daily(path)
    return sorted(p.name for p in folder.iterdir() if p.name.startswith(NAME)) if folder.is_dir() else []

def wait_for(check, timeout=30.0):
    deadline = time.monotonic() + timeout
    while not (value := check()):
        assert time.monotonic() < deadline, 'timed out'
        time.sleep(.05)
    return value

def todays(path):  # today's backup once no partial is left
    folder = daily(path)
    return wait_for(lambda: (folder / today()).is_file() and not any(n.endswith('.partial') for n in copies(folder)) and folder / today())

def database(backup, tmp_path):
    """The database inside a backup ZIP, written next to the test (so nothing new appears beside the backups)."""
    import zipfile
    path = tmp_path / f'{backup.name}.sqlite'
    path.write_bytes(zipfile.ZipFile(backup).read('memory.sqlite'))  # P26 (supervisor): the memory module's file (was state/superme.sqlite)
    return path

def check_again(data_dir):
    from superme.core.backup import daily
    from superme.core.paths import RuntimePaths
    daily(RuntimePaths.from_data_dir(data_dir))

def counts(path):
    with closing(sqlite3.connect(path)) as db:
        assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
        names = db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' AND sql NOT LIKE 'CREATE VIRTUAL%'")
        return {n: db.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone() for (n,) in names.fetchall()}

def logs(data_dir):
    return b''.join(p.read_bytes() for p in (data_dir / 'logs').glob('hub.jsonl*')).decode()

"""Contract §2 / §4 (location and format as changed by P18d): today's backup after a start; the newest seven dates kept, look-alike names
untouched; one a day; a failed backup logged by error class only while the backend keeps answering, and retried at the next check."""
from __future__ import annotations

import os
import re
import sqlite3
from contextlib import closing

from .conftest import BODY, MEMORY, NAME, check_again, copies, database, logs, today, todays, wait_for

OLD = [f'{NAME}2025010{d}.zip' for d in range(1, 10)]
OTHERS = [f'{NAME}2025010.zip', f'{NAME}202501010.zip', f'{NAME}20250101.zip.bak', f'{NAME}2025-01-01.zip', f'{NAME}yyyymmdd.zip',
          f'copy-{NAME}20250101.zip', 'notes.txt']
LATER = {'approach': 'a', 'outcome': 'ok', 'scope': 'p18b'}

def titles(path):
    with closing(sqlite3.connect(path)) as db:
        return {row[0] for row in db.execute('SELECT title FROM memory_entries')}

def test_a_start_makes_todays_backup_keeps_the_newest_seven_and_one_a_day(populated, start, data_dir, tmp_path):
    _, _, stop = populated
    folder = data_dir / 'backups' / 'daily'
    todays(folder)
    stop()
    todays(folder).unlink()  # taken as the populated backend started, possibly before its writes
    for n, name in enumerate([*OLD, *OTHERS, f'{NAME}20250108.zip.partial']):  # the last one: an earlier backup cut short
        (folder / name).write_bytes(name.encode())
        os.utime(folder / name, (2e9 - n * 86400,) * 2)  # 20250101 has the newest file time
    dated = lambda: [n for n in copies(folder) if re.fullmatch(r'superme-backup-[0-9]{8}\.zip', n)]  # noqa: E731
    with start():
        made = todays(folder)
        wait_for(lambda: len(dated()) <= 7, 10)
    assert dated() == [*OLD[3:], today()] and {n: (folder / n).read_bytes() for n in OTHERS} == {n: n.encode() for n in OTHERS}
    assert BODY.encode() in database(made, tmp_path).read_bytes() and titles(database(made, tmp_path)) == titles(data_dir / 'state/superme.sqlite')
    seen = made.stat()
    with start() as active:  # same day: the start's check and one more leave the backup as it is
        assert active.post(MEMORY, json={'title': 'Written after the backup', **LATER}).status_code == 201
        check_again(data_dir)
    assert dated() == [*OLD[3:], today()] and (made.stat().st_ino, made.stat().st_mtime_ns) == (seen.st_ino, seen.st_mtime_ns)
    assert 'Written after the backup' not in titles(database(made, tmp_path)) and 'auto_backup_failed' not in logs(data_dir)

def test_a_failed_backup_is_logged_and_the_next_check_retries(populated, start, data_dir, tmp_path):
    _, _, stop = populated
    folder = data_dir / 'backups' / 'daily'
    todays(folder)
    stop()
    todays(folder).unlink()
    folder.chmod(0o500)  # no new file in backups/daily (as on a full disk) while the start checks
    try:
        with start() as active:
            failed = wait_for(lambda: [line for line in logs(data_dir).splitlines() if 'auto_backup_failed' in line])
            assert all('Error"' in line and str(data_dir) not in line and 'superme' not in line for line in failed), failed
            assert active.get(MEMORY).status_code == 200 and copies(folder) == []
            folder.chmod(0o700)
            assert active.post(MEMORY, json={'title': 'Written later', **LATER}).status_code == 201
            check_again(data_dir)  # the next hour's check
    finally:
        folder.chmod(0o700)
    assert copies(folder) == [today()] and 'Written later' in titles(database(folder / today(), tmp_path))

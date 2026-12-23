"""`python -m superme --data-dir <dir> --restore <zip>` with the backend stopped puts the backup back (data equal to the
backup, the previous files kept in backups/pre-restore-<UTC>, the token untouched); a running backend gives 2 and any invalid
archive gives 1, both leaving the data directory byte-identical."""
from __future__ import annotations

import io
import json
import zipfile

import pytest

from .conftest import MEMORY, listings, rebuild, restore, sha, take_backup, tree

def test_restore_round_trip_keeps_pre_restore_and_token(populated, start, data_dir, tmp_path, capsys):
    active, backed_up, stop = populated
    archive = tmp_path / 'backup.zip'
    archive.write_bytes(take_backup(active).content)
    response = active.post(MEMORY, json={'title': 'Added after backup', 'approach': 'later', 'outcome': 'later', 'scope': 'p9'})
    assert response.status_code == 201, response.text
    stop()  # stop the backend: releases the instance lock
    settings = data_dir / 'config/settings.yaml'
    settings.write_bytes(settings.read_bytes() + b'# changed after backup\n')
    token = (data_dir / 'config/admin-token').read_bytes()
    changed_db = (data_dir / 'state/superme.sqlite').read_bytes()
    capsys.readouterr()
    assert restore(data_dir, archive) == 0
    printed = capsys.readouterr().out
    assert 'MCP, API, Skills and Tools were not changed' in printed, printed  # only memory and Library come back
    assert (data_dir / 'config/admin-token').read_bytes() == token
    assert settings.read_bytes().endswith(b'# changed after backup\n')  # settings are not part of a backup
    kept = sorted((data_dir / 'backups').glob('pre-restore-*'))
    assert len(kept) == 1, kept
    import sqlite3
    with sqlite3.connect(kept[0] / 'state/superme.sqlite') as previous:  # the whole replaced database, as it was
        assert ('Added after backup',) in previous.execute('SELECT title FROM memory_entries').fetchall()
    assert changed_db
    with start() as again:  # first start after the restore: the backed-up data is what the user sees
        assert listings(again) == backed_up

def test_restore_refused_while_backend_runs(populated, data_dir, tmp_path):
    active, _, _ = populated
    archive = tmp_path / 'backup.zip'
    archive.write_bytes(take_backup(active).content)
    before = tree(data_dir)
    assert restore(data_dir, archive) == 2
    assert tree(data_dir) == before
    assert not list((data_dir / 'backups').glob('pre-restore-*'))  # backups/ also holds the daily backups

def test_invalid_archives_are_refused_without_change(populated, data_dir, tmp_path, subtests):
    active, _, stop = populated
    original = take_backup(active).content
    stop()
    with zipfile.ZipFile(io.BytesIO(original)) as backup:
        schema = json.loads(backup.read('manifest.json'))['schema_version']
    def entry(name, data):
        return lambda m, f: (f.__setitem__(name, data), m['files'].append({'path': name, 'size': len(data), 'sha256': sha(data)}))
    def missing(m, f):
        f.pop('mcp.yaml')  # a listed module file is missing (was resources.html)
    def wrong_hash(m, f):
        next(i for i in m['files'] if i['path'] == 'memory.sqlite')['sha256'] = '0' * 64  # was state/superme.sqlite
    cases = {
        'not a zip': None,
        'wrong sha256': wrong_hash,
        'unknown format': lambda m, f: m.update(format='other-backup'),
        'format_version 3': lambda m, f: m.update(format_version=3),  # 2 is the current format
        'higher schema_version': lambda m, f: m.update(schema_version=schema + 1),
        'dot-dot path': entry('skills/../config/admin-token', b'0' * 64 + b'\n'),
        'absolute path': entry('/skills/evil/SKILL.md', b'evil'),
        'path outside the allowed set': entry('logs/hub.jsonl', b'{}\n'),
        'extra file': lambda m, f: f.__setitem__('skills/extra.txt', b'not in the manifest'),
        'missing file': missing,
    }
    before = tree(data_dir)
    for label, edit in cases.items():
        with subtests.test(case=label):
            archive = tmp_path / f'{label.replace(" ", "-")}.zip'
            archive.write_bytes(b'PK not really a zip' if edit is None else rebuild(original, edit))
            assert restore(data_dir, archive) == 1
            assert tree(data_dir) == before
            assert not list((data_dir / 'backups').glob('pre-restore-*'))

def test_failed_restore_puts_every_original_file_back(populated, data_dir, tmp_path):
    """A failure part-way (here the database cannot be written) keeps the current data, exit 1, nothing lost."""
    active, _, stop = populated
    archive = tmp_path / 'backup.zip'
    archive.write_bytes(take_backup(active).content)
    stop()
    before = tree(data_dir)  # includes the daily backup taken at start
    database = data_dir / 'state/superme.sqlite'
    database.chmod(0o400)  # the replacement of memory and Library fails after the current database was kept aside
    try:
        code = restore(data_dir, archive)
    finally:
        database.chmod(0o600)
    assert code == 1
    assert tree(data_dir, skip=('logs/', 'backups/')) == {k: v for k, v in before.items() if not k.startswith(('logs/', 'backups/'))}

def test_a_backup_that_unpacks_to_more_than_it_may_is_refused(populated, tmp_path, monkeypatch):
    from superme.core import backup
    from superme.core.errors import HubError
    active, _, stop = populated
    original = take_backup(active).content
    path = tmp_path / 'backup.zip'
    def refused(data, words):
        path.write_bytes(data)
        with pytest.raises(HubError) as caught:
            backup.contents(path)
        assert words in caught.value.message
    monkeypatch.setattr(backup, 'UNPACKED_LIMIT', 1000)
    refused(original, 'too large')
    monkeypatch.undo()
    with zipfile.ZipFile(io.BytesIO(original)) as archive:  # its directory names one byte where a megabyte unpacks
        files = {name: archive.read(name) for name in archive.namelist()}
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in {**files, 'skills/x/big': b'0' * (1 << 20)}.items():
            archive.writestr(name, data)
        archive.getinfo('skills/x/big').file_size = 1
    refused(out.getvalue(), 'not a readable')
    refused(rebuild(original, lambda manifest, files: files.__setitem__('mcp.yaml', b'- &a [x]\n- *a\n')), 'cannot be read')

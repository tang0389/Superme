"""Contract §3: `python -m superme --data-dir <dir> --restore <zip>` with the backend stopped puts the backup back (data equal to the
backup, the previous files kept in backups/pre-restore-<UTC>, the token untouched); a running backend gives 2 and any invalid
archive gives 1, both leaving the data directory byte-identical."""
from __future__ import annotations

import io
import json
import zipfile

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
    token = (data_dir / 'config/token').read_bytes()
    changed_db = (data_dir / 'state/superme.sqlite').read_bytes()
    capsys.readouterr()
    assert restore(data_dir, archive) == 0
    printed = capsys.readouterr().out
    assert 'keychain' in printed.lower(), printed  # §3: credential values stay in the Keychain
    assert (data_dir / 'config/token').read_bytes() == token
    with zipfile.ZipFile(archive) as backup:
        assert settings.read_bytes() == backup.read('config/settings.yaml')
        assert sha((data_dir / 'state/superme.sqlite').read_bytes()) == sha(backup.read('state/superme.sqlite'))
    kept = sorted((data_dir / 'backups').glob('pre-restore-*'))
    assert len(kept) == 1, kept
    assert (kept[0] / 'config/settings.yaml').read_bytes().endswith(b'# changed after backup\n')
    assert (kept[0] / 'state/superme.sqlite').read_bytes() == changed_db
    assert any((kept[0] / 'skills').rglob('SKILL.md'))
    with start() as again:  # first start after the restore: the backed-up data is what the user sees
        assert listings(again) == backed_up

def test_restore_refused_while_backend_runs(populated, data_dir, tmp_path):
    active, _, _ = populated
    archive = tmp_path / 'backup.zip'
    archive.write_bytes(take_backup(active).content)
    before = tree(data_dir)
    assert restore(data_dir, archive) == 2
    assert tree(data_dir) == before
    assert not (data_dir / 'backups').exists()

def test_invalid_archives_are_refused_without_change(populated, data_dir, tmp_path, subtests):
    active, _, stop = populated
    original = take_backup(active).content
    stop()
    with zipfile.ZipFile(io.BytesIO(original)) as backup:
        schema = json.loads(backup.read('manifest.json'))['schema_version']
    def entry(name, data):
        return lambda m, f: (f.__setitem__(name, data), m['files'].append({'path': name, 'size': len(data), 'sha256': sha(data)}))
    def missing(m, f):
        f.pop('config/settings.yaml')
    def wrong_hash(m, f):
        next(i for i in m['files'] if i['path'] == 'state/superme.sqlite')['sha256'] = '0' * 64
    cases = {
        'not a zip': None,
        'wrong sha256': wrong_hash,
        'unknown format': lambda m, f: m.update(format='other-backup'),
        'format_version 2': lambda m, f: m.update(format_version=2),
        'higher schema_version': lambda m, f: m.update(schema_version=schema + 1),
        'dot-dot path': entry('skills/../config/token', b'0' * 64 + b'\n'),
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
            assert not (data_dir / 'backups').exists()

def test_failed_restore_puts_every_original_file_back(populated, data_dir, tmp_path):
    """§3: a failure part-way (here the skills folder cannot be moved aside) puts the original files back, exit 1, nothing lost."""
    active, _, stop = populated
    archive = tmp_path / 'backup.zip'
    archive.write_bytes(take_backup(active).content)
    stop()
    before = tree(data_dir)
    skills = data_dir / 'skills'
    skills.chmod(0o500)  # the move of skills/ fails after the database and settings were already moved aside
    try:
        code = restore(data_dir, archive)
    finally:
        skills.chmod(0o700)
    assert code == 1
    assert tree(data_dir, skip=('logs/', 'backups/')) == before

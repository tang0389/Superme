"""Contract §2 / §3: GET lists the daily copies newest first; a copy in state/, an uploaded P9 ZIP or an uploaded .bak copy is staged as
<data_dir>/restore-pending (202, embedded so restarting is false); a name not in state/ and a bad file are refused and store nothing;
staging changes no existing data."""
from __future__ import annotations

from contextlib import closing
import io
import json
import sqlite3
import zipfile

from .conftest import NAME, RESTORE, SKIP, STAGED, pending, rebuild, take_backup, today, todays, tree, unstage, upload, user_version

def test_list_and_stage_a_copy_or_an_upload(populated, data_dir):
    active, _, _ = populated
    state = data_dir / 'backups' / 'daily'  # P18d: the daily backups (ZIPs) live here
    made = todays(state)
    backup = take_backup(active).content
    for day in ('20250101', '20250102'):  # earlier days' backups, as the daily task leaves them
        (state / f'{NAME}{day}.zip').write_bytes(made.read_bytes())
    before = tree(data_dir, skip=SKIP)
    listed = active.get(RESTORE)
    assert listed.status_code == 200 and list(listed.json()) == ['copies'], listed.text
    assert [c['name'] for c in listed.json()['copies']] == [today(), f'{NAME}20250102.zip', f'{NAME}20250101.zip']
    for c in listed.json()['copies']:
        assert ''.join(filter(str.isdigit, c['date']))[:8] == c['name'][-12:-4] and c['size'] == (state / c['name']).stat().st_size, c
    whole = (data_dir / 'state/superme.sqlite').read_bytes()  # an old P18b whole-database copy is still accepted as a file
    for label, choose in (('copy', lambda: active.post(RESTORE, json={'copy': f'{NAME}20250102.zip'})),
                          ('zip', lambda: upload(active, backup, 'superme-backup-20250104-101500.zip')),
                          ('bak', lambda: upload(active, whole, 'superme.sqlite.bak.20250103'))):
        unstage(data_dir)
        response = choose()
        assert (response.status_code, response.json()) == (202, STAGED) and pending(data_dir).exists(), (label, response.text)
    unstage(data_dir)
    refused = active.post(RESTORE, json={'copy': f'{NAME}20250105.zip'})  # not among the daily backups
    assert 400 <= refused.status_code < 500 and not pending(data_dir).exists(), refused.text
    assert tree(data_dir, skip=SKIP) == before and [c['name'] for c in active.get(RESTORE).json()['copies']][0] == today()

def test_a_bad_file_gets_422_and_nothing_is_stored(populated, data_dir, tmp_path):
    active, _, _ = populated
    made = todays(data_dir / 'state')
    original = take_backup(active).content
    with zipfile.ZipFile(io.BytesIO(original)) as archive:
        schema = json.loads(archive.read('manifest.json'))['schema_version']
    def wrong_hash(manifest, files):
        next(i for i in manifest['files'] if i['path'] == 'memory.sqlite')['sha256'] = '0' * 64  # P26 (supervisor): was state/superme.sqlite
    newer, foreign = tmp_path / 'newer', tmp_path / 'foreign'
    newer.write_bytes((data_dir / 'state/superme.sqlite').read_bytes())
    user_version(newer, 1)
    with closing(sqlite3.connect(foreign)) as db:  # opens as SQLite, but is not a Superme database
        db.executescript('CREATE TABLE notes (body TEXT); INSERT INTO notes VALUES (1);')
    bad = {'not-a-zip.zip': b'PK not really a zip', 'superme-backup-hash.zip': rebuild(original, wrong_hash),
           'superme-backup-newer.zip': rebuild(original, lambda m, f: m.update(schema_version=schema + 1)),
           f'{NAME}20250106': newer.read_bytes(), f'{NAME}20250107': foreign.read_bytes(), f'{NAME}20250108': b'not a database\n' * 512}
    before = tree(data_dir, skip=('logs/', 'clients/'))
    for name, data in bad.items():
        response = upload(active, data, name)
        assert response.status_code == 422 and not pending(data_dir).exists(), (name, response.status_code, response.text)
    assert tree(data_dir, skip=('logs/', 'clients/')) == before

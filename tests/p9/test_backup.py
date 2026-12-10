"""Contract §2: GET /api/v1/backup returns exactly manifest.json, the SQLite snapshot, settings.yaml and the skill copies, each listed with
size and sha256; never the token, logs, server.json, the lock or -wal/-shm; a snapshot taken under concurrent writes is complete."""
from __future__ import annotations

from datetime import datetime, timezone
import io
import json
import re
import sqlite3
import threading
import zipfile

from .conftest import BACKUP, BODY, sha, take_backup, tree

DISPOSITION = re.compile(r'attachment; filename="superme-backup-(\d{8}-\d{6})\.zip"')

def snapshot_db(data, tmp_path, name='snapshot.sqlite'):
    path = tmp_path / name
    path.write_bytes(data)
    connection = sqlite3.connect(path)
    assert connection.execute('PRAGMA integrity_check').fetchone() == ('ok',)
    return connection

def test_backup_contents_manifest_exclusions_and_filename(populated, data_dir, tmp_path):
    active, _, _ = populated
    (data_dir / 'server.json').write_text('{"url": "http://127.0.0.1:1"}')  # as the runner writes it while listening
    token = (data_dir / 'config/token').read_text().strip() if (data_dir / 'config/token').exists() else None
    before = {k for k in tree(data_dir) if not k.endswith(('-wal', '-shm'))}
    response = take_backup(active)
    stamp = DISPOSITION.fullmatch(response.headers['content-disposition'])
    assert stamp, response.headers['content-disposition']
    taken = datetime.strptime(stamp.group(1), '%Y%m%d-%H%M%S').replace(tzinfo=timezone.utc)
    assert abs((datetime.now(timezone.utc) - taken).total_seconds()) < 120, taken  # UTC, not local time
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    names = set(archive.namelist())
    modules = {f'{m}.sqlite' for m in ('memory', 'library', 'graph', 'wiki')} | {f'{m}.yaml' for m in ('mcp', 'api', 'tools', 'skills')}
    assert {n for n in names if not n.startswith('skills/')} == {'manifest.json', *modules}, names  # P26 (supervisor): one file per module
    manifest = json.loads(archive.read('manifest.json'))
    assert set(manifest) == {'format', 'format_version', 'schema_version', 'created_at', 'modules', 'files'}, manifest
    assert manifest['format'] == 'superme-backup' and manifest['format_version'] == 2, manifest
    datetime.fromisoformat(manifest['created_at'].replace('Z', '+00:00'))
    assert sorted(f['path'] for f in manifest['files']) == sorted(names - {'manifest.json'}), manifest['files']
    for item in manifest['files']:
        assert set(item) == {'path', 'size', 'sha256'}, item
        data = archive.read(item['path'])
        assert item['size'] == len(data) and item['sha256'] == sha(data), item['path']
    listed = archive.read('skills.yaml').decode()  # P26 (supervisor): each skill recorded as added, its files carried
    assert all(item['name'] in listed and f"skills/{item['name']}/SKILL.md" in names for item in active.get('/api/v1/skills').json()['items']), listed
    with sqlite3.connect(data_dir / 'state/superme.sqlite') as live:
        current = live.execute('PRAGMA user_version').fetchone()[0]
    snapshot = snapshot_db(archive.read('memory.sqlite'), tmp_path)
    assert snapshot.execute('PRAGMA user_version').fetchone()[0] == manifest['schema_version'] == current
    assert BODY.encode() in archive.read('memory.sqlite')  # the memory written through the API is in the snapshot
    if token:
        assert all(token.encode() not in archive.read(name) for name in names), 'the token must never enter a backup'
    log = ''.join(p.read_text() for p in sorted((data_dir / 'logs').glob('hub.jsonl*')))
    events = [line for line in log.splitlines() if 'backup_created' in line]
    assert events and all(str(data_dir) not in line and BODY not in line for line in events), events
    after = {k for k in tree(data_dir) if not k.endswith(('-wal', '-shm'))}
    assert after == before, after ^ before  # no intermediate file remains in the data directory

def test_snapshot_under_concurrent_writes_is_complete(populated, data_dir, tmp_path):
    """Another connection commits 50-row batches throughout the request; the snapshot holds only whole batches, at least those committed before."""
    active, _, _ = populated
    writer = sqlite3.connect(data_dir / 'state/superme.sqlite', timeout=30, check_same_thread=False)
    # P18d: only memory and Library rows travel, so the probe batches are memory topics (title "<batch>-<n>")
    probe = "INSERT INTO memory_topics (id, title, title_key, description, summary, version, created_at, updated_at) VALUES (?, ?, ?, '', '', 1, 't', 't')"
    committed, stop, errors = [0], threading.Event(), []
    first_batches = threading.Event()
    def write():
        try:
            while not stop.is_set():
                with writer:
                    writer.executemany(probe, [(f'p9-{committed[0]}-{n}', f'{committed[0]}-{n}', f'p9-{committed[0]}-{n}') for n in range(50)])
                committed[0] += 1
                if committed[0] >= 5:
                    first_batches.set()
        except Exception as error:  # surfaced below
            errors.append(repr(error))
            first_batches.set()
    thread = threading.Thread(target=write)
    thread.start()
    try:
        assert first_batches.wait(30)
        floor = committed[0]
        response = take_backup(active)
    finally:
        stop.set()
        thread.join(30)
        writer.close()
    assert not errors, errors
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    snapshot = snapshot_db(archive.read('memory.sqlite'), tmp_path)
    sizes = dict(snapshot.execute("SELECT CAST(substr(id, 4, instr(substr(id, 4), '-') - 1) AS INTEGER), COUNT(*) FROM memory_topics "
                                  "WHERE id LIKE 'p9-%' GROUP BY 1").fetchall())
    assert len(sizes) >= floor and set(sizes.values()) == {50} and sorted(sizes) == list(range(len(sizes))), (floor, sizes)

def test_backup_requires_token_and_keeps_host_and_origin_rules(start, data_dir):
    with start(require_token=True) as active:
        token = (data_dir / 'config/token').read_text().strip()
        bearer = {'Authorization': f'Bearer {token}'}
        refused = active.get(BACKUP)
        assert refused.status_code == 401 and refused.json()['error']['code'] == 'unauthorized', refused.text
        assert active.get(BACKUP, headers={'Authorization': 'Bearer ' + 'f' * 64}).status_code == 401
        assert active.get(BACKUP, headers={**bearer, 'Host': 'evil.example'}).status_code == 400
        assert active.get(BACKUP, headers={**bearer, 'Origin': 'https://evil.example'}).status_code == 403
        assert DISPOSITION.fullmatch(take_backup(active, bearer).headers['content-disposition'])
        assert active.get('/backend' + BACKUP, headers=bearer).status_code == 200  # the /backend/ prefix the UI uses

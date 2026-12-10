"""Contract §4: a restore (Settings: chosen, checked, staged, applied at the next start; or --restore) replaces only the six memory and
Library tables. Resources, clients, retrieval settings, settings.yaml, skill files and the token stay; the whole current database goes to
backups/pre-restore-* and memory/qdrant is moved aside (P9); full-text search finds the restored entries. Daily ZIPs, P9 ZIPs (older
schema, with settings.yaml and skills) and P18b whole copies are accepted and give only their six tables; a newer schema is refused."""
from __future__ import annotations

from contextlib import ExitStack, closing
import io
import json
import sqlite3
import sys
import zipfile

from .conftest import (FOLDERS, MEMORY, RESTORE, RETRIEVAL, SERVERS, V13, app, applied, copy_database, folder, found, kept, memory, ok, pending,
                       rebuild, recalled, resources, restore, sha, staged, take_backup, todays_zip, topic, tree, upload, user_version)

OUTSIDE = ('logs/', 'state/', 'memory/', 'backups/', 'restore-pending', 'clients/')  # everything else must stay byte for byte
A = 'a1300000-0000-4000-8000-00000000000a'  # V13's one listed entry; it has one past version

def entries(active):
    return [item['title'] for item in ok(active.get(MEMORY))['items']]

def test_restoring_a_daily_backup_replaces_only_memory_and_library(start, sandbox, data_dir):
    with start() as active:
        resources(active, sandbox, 'before')
        first = memory(active, 'Lanternfish caching', 'lanternfish', details=[{'kind': 'identifier', 'value': 'arXiv:2401.00001'}])
        first = ok(active.patch(f"{MEMORY}/{first['id']}", json={'expected_version': first['version'], 'outcome': 'checked'}))
        topic(active, 'Caching', first)
        folder(active, sandbox, 'Docs')
    todays_zip(data_dir).unlink()  # the first start's daily ZIP predates the writes
    with ExitStack() as stack:
        active = stack.enter_context(start())
        name = todays_zip(data_dir).name
        backed_up = recalled(active)
        topic(active, 'Later topic', memory(active, 'Zephyrine later entry', 'zephyrine'))
        ok(active.patch(f"{MEMORY}/{first['id']}", json={'expected_version': first['version'], 'title': 'Renamed after the backup'}))
        folder(active, sandbox, 'Later')
        resources(active, sandbox, 'after')
        current = ok(active.get(RETRIEVAL))
        ok(active.put(f'{RETRIEVAL}/ranking', json={'expected_version': current['version'], **current['ranking'], 'top_k': current['ranking']['top_k'] + 1}))
        before = kept(active)
        assert ok(active.get(RESTORE))['copies'][0]['name'] == name
        staged(active.post(RESTORE, json={'copy': name}), data_dir)
    settings = data_dir / 'config/settings.yaml'
    settings.write_bytes(settings.read_bytes() + b'# changed after the backup\n')
    (data_dir / 'memory/qdrant').mkdir(parents=True, exist_ok=True)
    (data_dir / 'memory/qdrant/marker').write_text('vectors')
    others = tree(data_dir, skip=OUTSIDE)
    printed = applied(data_dir)
    [aside] = (data_dir / 'backups').glob('pre-restore-*')
    [database] = aside.rglob('superme.sqlite')
    with closing(sqlite3.connect(f'file:{database}?mode=ro', uri=True)) as db:  # the whole current database, kept for finding things again
        assert {'Zephyrine later entry', 'Renamed after the backup'} <= {t for (t,) in db.execute('SELECT title FROM memory_entries')}
        assert db.execute('SELECT COUNT(*) FROM mcp_servers').fetchone() == (2,)
    assert aside.name in printed and [p.read_text() for p in aside.rglob('marker')] == ['vectors']
    assert not (data_dir / 'memory/qdrant/marker').exists() and tree(data_dir, skip=OUTSIDE) == others
    with start() as again:
        assert recalled(again) == backed_up and kept(again) == before
        assert found(again, 'lanternfish') == ['Lanternfish caching'] and found(again, 'zephyrine') == []

def old_zip(tmp_path):
    """A P9 backup made at schema 13: the whole database (V13), settings.yaml and a skill file, each in the manifest."""
    with closing(sqlite3.connect(tmp_path / 'v13.sqlite')) as db:
        db.executescript(V13.read_text())
    files = {'state/superme.sqlite': (tmp_path / 'v13.sqlite').read_bytes(), 'config/settings.yaml': b'port: 9\n# OLD_SETTINGS_SENTINEL\n',
             'skills/0d2c9e3e-0000-4000-8000-000000000009/SKILL.md': b'---\nname: old-skill\ndescription: d\n---\nOLD_SKILL_SENTINEL\n'}
    manifest = {'format': 'superme-backup', 'format_version': 1, 'schema_version': 13, 'created_at': '2026-11-11T09:00:00Z',
                'files': [{'path': n, 'size': len(b), 'sha256': sha(b)} for n, b in files.items()]}
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as bundle:
        for name, data in {'manifest.json': json.dumps(manifest).encode(), **files}.items():
            bundle.writestr(name, data)
    return out.getvalue()

def test_an_old_p9_zip_and_an_old_whole_copy_give_back_only_their_memory_and_library(start, sandbox, data_dir, tmp_path):
    other = sandbox / 'elsewhere'
    with app(other) as active:  # the database a P18b whole copy was taken from, with a resource of its own
        memory(active, 'Kestrelwood from the copy', 'kestrelwood')
        folder(active, sandbox, 'CopyDocs')
        ok(active.post(SERVERS, json={'name': 'p18d-mcp-copy', 'config': {'transport': 'stdio', 'command': sys.executable, 'args': []}}), 201)
    copy = copy_database(other / 'state/superme.sqlite', tmp_path / 'superme.sqlite.bak.20250102')
    with ExitStack() as stack:
        active = stack.enter_context(start())
        resources(active, sandbox, 'now')
        memory(active, 'Current entry', 'currentword')
        folder(active, sandbox, 'Current')
        before = kept(active)
        staged(upload(active, old_zip(tmp_path), 'superme-backup-20261111-090000.zip'), data_dir)
    others = tree(data_dir, skip=OUTSIDE)
    applied(data_dir)
    with start() as again:  # migrated on a temporary copy, then only its tables taken: A with its history, no folders
        assert [i['id'] for i in ok(again.get(MEMORY))['items']] == [A] and len(ok(again.get(f'{MEMORY}/{A}/history'))['items']) == 1
        assert ok(again.get(FOLDERS))['items'] == [] and kept(again) == before and found(again, 'quillmesh') == entries(again)
    assert tree(data_dir, skip=OUTSIDE) == others  # the ZIP's settings.yaml and skill file were not used
    assert restore(data_dir, copy) == 0  # --restore with Superme stopped
    with start() as again:
        assert entries(again) == ['Kestrelwood from the copy'] and [f['name'] for f in ok(again.get(FOLDERS))['items']] == ['CopyDocs']
        assert kept(again) == before and found(again, 'kestrelwood') == ['Kestrelwood from the copy']
    assert tree(data_dir, skip=OUTSIDE) == others

def test_a_backup_from_a_newer_schema_is_refused_and_nothing_changes(start, data_dir, tmp_path):
    with ExitStack() as stack:
        active = stack.enter_context(start())
        memory(active, 'Stays as it is', 'unchanged')
        bak = copy_database(data_dir / 'state/superme.sqlite', tmp_path / 'superme.sqlite.bak.20990101')
        user_version(bak, 1)
        def newer(manifest, files):  # what a later Superme writes: its database and manifest one schema ahead
            (tmp_path / 'inside.sqlite').write_bytes(files['memory.sqlite'])  # P26 (supervisor): a module file (was state/superme.sqlite)
            user_version(tmp_path / 'inside.sqlite', 1)
            files['memory.sqlite'] = data = (tmp_path / 'inside.sqlite').read_bytes()
            next(i for i in manifest['files'] if i['path'] == 'memory.sqlite').update(size=len(data), sha256=sha(data))
            manifest['schema_version'] += 1
        zipped = tmp_path / 'superme-backup-20990101-000000.zip'
        zipped.write_bytes(rebuild(take_backup(active).content, newer))
        before = tree(data_dir, skip=('logs/', 'clients/'))
        for path in (zipped, bak):
            response = upload(active, path.read_bytes(), path.name)
            assert response.status_code == 422 and not pending(data_dir).exists(), (path.name, response.text)
        assert tree(data_dir, skip=('logs/', 'clients/')) == before
    before = tree(data_dir)
    for path in (zipped, bak):  # --restore with Superme stopped
        assert restore(data_dir, path) == 1 and tree(data_dir) == before, path.name
    assert not list(data_dir.glob('backups/pre-restore-*'))
    with start() as again:
        assert entries(again) == ['Stays as it is']

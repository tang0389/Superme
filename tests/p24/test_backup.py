"""§8 backups: wiki_pages and wiki_history are in a backup and a restore replaces them (pages, texts, history and every version as they
were at the backup; the restore message counts the wiki pages); a backup from before P24 (tests/p21/fixtures/v18.sql at schema 18)
leaves the wiki empty, while pre-restore keeps the whole database it replaced. Real SQLite, in-process app opened
and closed around the restore CLI, self-made Library."""
from __future__ import annotations

from contextlib import closing
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import zipfile

from .conftest import Wiki, history, index, opened, register, restore, restored_pages, ui_delete, ui_history, ui_list, ui_page, ui_version

V18 = Path(__file__).parents[1] / 'p21/fixtures/v18.sql'
WIKI_TABLES = ('wiki_pages', 'wiki_history')

def view(active):
    """The wiki as the user sees it: the list, each page, its history and every version."""
    pages = {row['name']: (ui_page(active, row['name']), ui_history(active, row['name'])) for row in ui_list(active)}
    return {'list': ui_list(active), 'pages': pages,
            'versions': {name: [ui_version(active, name, v) for v, _, _ in rows] for name, (_, rows) in pages.items()}}

def counts(database, tables):
    with closing(sqlite3.connect(database)) as db:
        return {name: db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in tables}

def test_a_backup_carries_the_wiki_and_a_restore_brings_it_back(data_dir, lib, tmp_path, capsys):
    with opened(data_dir) as active:
        register(active, lib, 'Raw', 'raw')
        w = Wiki(active)
        w.create('GRPO', '# GRPO\n')
        w.create('DAPO', 'See [[GRPO]].\n')
        w.edit('DAPO', 1, old='See', new='Read')
        w.edit('DAPO', 2, text='Read [[GRPO]] twice.\n')
        saved, response = view(active), active.get('/api/v1/backup')
        assert response.status_code == 200, response.text
        w.create('Later', 'Written after the backup.\n')
        w.edit('DAPO', 3, old='twice', new='three times')
        ui_delete(active, 'GRPO')
    (archive := tmp_path / 'backup.zip').write_bytes(response.content)
    (snapshot := tmp_path / 'snapshot.sqlite').write_bytes(zipfile.ZipFile(io.BytesIO(response.content)).read('wiki.sqlite'))  # P26 (supervisor): the wiki module's file
    assert {name: n > 0 for name, n in counts(snapshot, WIKI_TABLES).items()} == dict.fromkeys(WIKI_TABLES, True)
    capsys.readouterr()
    assert restore(data_dir, archive) == 0
    assert restored_pages(capsys.readouterr().out) == 2
    with opened(data_dir) as active:
        assert view(active) == saved
        assert [row[1] for row in history(Wiki(active).read(page='DAPO', history=True))[0]] == ['edit', 'edit', 'create']

def old_backup(tmp_path, lib):
    """A backup made before P24: the schema-18 database of tests/p21/fixtures/v18.sql (its folder pointed at raw/) and a P18d manifest."""
    with closing(sqlite3.connect(tmp_path / 'v18.sqlite')) as db:
        db.executescript(V18.read_text().replace('@LIB@', os.path.realpath(lib / 'raw')))
    parts = {'state/superme.sqlite': (tmp_path / 'v18.sqlite').read_bytes(), 'resources.html': b'<!doctype html><title>Superme resources</title>'}
    manifest = {'format': 'superme-backup', 'format_version': 1, 'schema_version': 18, 'created_at': '2026-11-17T09:00:00Z',
                'files': [{'path': name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()} for name, data in parts.items()]}
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as bundle:
        for name, data in {'manifest.json': json.dumps(manifest).encode(), **parts}.items():
            bundle.writestr(name, data)
    (archive := tmp_path / 'superme-backup-20261117.zip').write_bytes(out.getvalue())
    return archive

def test_a_backup_from_before_p24_leaves_the_wiki_empty(data_dir, lib, tmp_path):
    with opened(data_dir) as active:
        w = Wiki(active)
        for name in ('INDEX', 'GRPO', 'DAPO'):  # adapted (user 2026-12-08: no import): pages an Agent writes
            w.create(name, f'# {name}\n')
        assert len(ui_list(active)) == 3
    assert restore(data_dir, old_backup(tmp_path, lib)) == 0
    with opened(data_dir) as active:
        assert ui_list(active) == [] and index(Wiki(active).read())[1] == {}
    [aside] = [path for path in (data_dir / 'backups').glob('pre-restore-*/**/superme.sqlite')]
    assert counts(aside, ('wiki_pages',)) == {'wiki_pages': 3}

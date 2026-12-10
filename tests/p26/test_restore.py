"""Contract §4 data modules: Superme checks the file and lists its modules with the counts Back up showed; the chosen ones are staged and
replaced at the next start row for row as they were at the backup, the rest stay as they were just before; the whole database goes to
backups/pre-restore-*; with Memory the vector directory goes there too and full-text search follows the restored entries, without Memory
the memory, its index and vectors stay. A daily backup has every module. Old backups (format_version 1 ZIP at schema 18, a bare database
copy) count as the four data modules, a subset may be chosen and the old upload form restores all four; --restore takes every data module
and says resources are restored in Settings. In-process app opened and closed around the start-up step, MemoryKeyring, self-made data."""
from __future__ import annotations

from contextlib import closing
import sqlite3

from p24.test_backup import old_backup

from .conftest import (CLI_SAYS, DATA, EVERY, FOLDERS, GRAPH, MARK, Graph, Wiki, apply, backup, check, cli, database, entry, found, listing,
                       memory_side, module_counts, names, ok, opened, pending, restore, rows, TABLES, todays_zip, unpacked, upload, world)

def only(table_rows, *modules):
    return {t: v for t, v in table_rows.items() if any(t in TABLES[m] for m in modules)}

def vectors(data_dir):
    (data_dir / 'memory/qdrant').mkdir(parents=True, exist_ok=True)
    (data_dir / 'memory/qdrant/marker').write_text('vectors')

def test_chosen_data_modules_come_back_row_for_row_and_the_rest_stays(data_dir, lib, keyring):
    with opened(data_dir, keyring) as active:
        made = world(active, lib, keyring)
        at_backup, archive = module_counts(active), backup(active)
    saved = rows(database(data_dir))
    with opened(data_dir) as active:  # after the backup: added, edited and deleted in every data module
        entry(active, 'Zephyrine later entry', 'zephyrine')
        first = ok(active.get(f"/api/v1/memory/entries/{made['entry']['id']}"))
        ok(active.patch(f"/api/v1/memory/entries/{first['id']}", json={'expected_version': first['version'], 'title': 'Renamed after the backup'}))
        ok(active.post(FOLDERS, json={'path': str(lib / 'Shelf'), 'name': 'Shelf', 'description': 'later'}), 201)
        Graph(active).node('technique', 'Later technique')
        assert active.delete(f"{GRAPH}/relations/{made['relation']}").status_code == 204
        w = Wiki(active)
        w.create('Later', '# Later\n')
        w.edit('Notes', 2, old='edited', new='changed')
        token, listed, _ = check(active, archive)
        assert listed == at_backup
        assert restore(active, token, ['memory', 'graph'])[0] == {} and pending(data_dir).exists()
    before = rows(database(data_dir))
    vectors(data_dir)
    printed = apply(data_dir)
    after = rows(database(data_dir))
    assert only(after, 'memory', 'graph') == only(saved, 'memory', 'graph') != only(before, 'memory', 'graph')
    assert only(after, 'library', 'wiki') == only(before, 'library', 'wiki') != only(saved, 'library', 'wiki')
    [aside] = (data_dir / 'backups').glob('pre-restore-*')
    [kept] = aside.rglob('superme.sqlite')
    with closing(sqlite3.connect(kept)) as db:  # the whole database it replaced
        assert {'Zephyrine later entry', 'Renamed after the backup'} <= {t for (t,) in db.execute('SELECT title FROM memory_entries')}
    assert aside.name in printed and [p.read_text() for p in aside.rglob('marker')] == ['vectors'] and not (data_dir / 'memory/qdrant/marker').exists()
    with opened(data_dir) as active:
        assert found(active, 'lanternfish') == ['Lanternfish caching'] and found(active, 'zephyrine') == []

def test_a_restore_without_memory_leaves_memory_its_index_and_vectors_alone(data_dir, lib, keyring):
    with opened(data_dir, keyring) as active:
        world(active, lib, keyring)
    todays_zip(data_dir).unlink()  # the first start's daily ZIP predates the world; the next start makes one after it
    with opened(data_dir) as active:
        daily = todays_zip(data_dir)
        at_backup = module_counts(active)
    assert set(unpacked(daily.read_bytes())[0]['modules']) == set(EVERY)  # §3: the daily backup has every module
    saved = rows(database(data_dir))
    with opened(data_dir) as active:
        entry(active, 'Zephyrine later entry', 'zephyrine')
        Graph(active).node('technique', 'Later technique')
        Wiki(active).create('Later', '# Later\n')
        token, listed, _ = check(active, copy=daily.name)
        assert listed == at_backup
        restore(active, token, ['wiki'])
    vectors(data_dir)
    before, memory = rows(database(data_dir)), memory_side(database(data_dir))
    apply(data_dir)
    after = rows(database(data_dir))
    assert only(after, 'wiki') == only(saved, 'wiki') != only(before, 'wiki')
    assert only(after, 'memory', 'library', 'graph') == only(before, 'memory', 'library', 'graph') and memory_side(database(data_dir)) == memory
    assert (data_dir / 'memory/qdrant/marker').read_text() == 'vectors' and not list((data_dir / 'backups').glob('pre-restore-*/**/marker'))
    with opened(data_dir) as active:
        assert found(active, 'zephyrine') == ['Zephyrine later entry']

def test_old_backups_restore_as_the_four_data_modules(data_dir, lib, keyring, sandbox, tmp_path):
    with opened(data_dir, keyring) as active:
        world(active, lib, keyring)
        resources = listing(active)
        old = old_backup(tmp_path, lib)  # P18d format_version 1 at schema 18: memory, a folder and a graph, no wiki tables
        token, listed, _ = check(active, old.read_bytes(), name=old.name)
        assert set(listed) == set(DATA) and listed['wiki'] == 0, listed
        restore(active, token, ['graph', 'wiki'])
    before = rows(database(data_dir))
    apply(data_dir)
    after = rows(database(data_dir))
    assert only(after, 'memory', 'library') == only(before, 'memory', 'library') and only(after, 'wiki') == {'wiki_pages': [], 'wiki_history': []}
    assert {'GRPO', 'DAPO', 'Entropy collapse'} <= names(database(data_dir), 'graph_nodes') and MARK['graph'] not in names(database(data_dir), 'graph_nodes')
    other = sandbox / 'copied'
    with opened(other) as active:
        entry(active, 'Kestrelwood from the copy', 'kestrelwood')
        Wiki(active).create('Copied', '# Copied\n')
    copy = tmp_path / 'superme.sqlite.bak.20261101'
    with closing(sqlite3.connect(database(other))) as src, closing(sqlite3.connect(copy)) as dst:
        src.backup(dst)  # a P18b whole-database copy
    with opened(data_dir) as active:
        assert set(check(active, copy.read_bytes(), name=copy.name)[1]) == set(DATA)
        response = upload(active, copy.read_bytes(), copy.name)  # the old form: every data module
        assert response.status_code == 202 and listing(active) == resources, response.text
    apply(data_dir)
    assert rows(database(data_dir)) == rows(database(other))
    with opened(data_dir) as active:
        assert found(active, 'kestrelwood') == ['Kestrelwood from the copy'] and listing(active) == resources

def test_restore_on_the_command_line_takes_the_data_modules_and_points_to_settings(data_dir, lib, keyring, sandbox, tmp_path, capsys):
    with opened(data_dir, keyring) as active:
        world(active, lib, keyring)
        (archive := tmp_path / 'superme-backup-20261209-120000.zip').write_bytes(backup(active))
    other = sandbox / 'other'
    with opened(other) as active:
        entry(active, 'Own entry', 'ownword')
        resources = listing(active)
    capsys.readouterr()
    assert cli(other, archive) == 0
    printed = capsys.readouterr()
    assert CLI_SAYS in printed.out + printed.err, printed
    assert rows(database(other)) == rows(database(data_dir))
    with opened(other) as active:
        assert listing(active) == resources and found(active, 'lanternfish') == ['Lanternfish caching'] and found(active, 'ownword') == []

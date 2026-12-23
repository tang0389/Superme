"""A restored MCP server comes back as it was switched: its first test selects the tools selected in the backup and turns it on only if
it was on; a backup that does not record them leaves it off. A credential name that two credentials share binds neither. A database
of a newer Superme is moved aside by --restore, never migrated or lost."""
from __future__ import annotations

import io
import json
from pathlib import Path
import sqlite3
import sys
import zipfile

import pytest
import yaml

from superme.core.credentials import MemoryKeyring

from .conftest import (APIS, CREDENTIALS, DATA, RESOURCES, SERVERS, apply, backup, check, cli, database, entry, found, listing, ok, opened, restore, rows)

FIXTURE = Path(__file__).resolve().parents[1] / 'mcp_servers/fixtures/upstream.py'

def edited(archive, name, change):
    """The backup with one YAML file changed, as a user may edit it."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(archive)) as old, zipfile.ZipFile(out, 'w') as new:
        for member in old.namelist():
            data = old.read(member)
            new.writestr(member, yaml.safe_dump(change(yaml.safe_load(data))).encode() if member == name else data)
    return out.getvalue()

def step(active, item, operation, payload=None):
    method = active.post if operation == 'test' else active.put
    return ok(method(f"{SERVERS}/{item['id']}/{operation}", json={'expected_version': item['version'], **(payload or {})}))

@pytest.fixture
def upstream(sandbox):
    folder = sandbox / 'fixture'
    folder.mkdir()
    (folder / 'control.json').write_text(json.dumps({'revision': 1, 'init_delay': 0, 'fail_start': False}))
    return {'transport': 'stdio', 'command': sys.executable, 'args': [str(FIXTURE), str(folder / 'events.jsonl'), str(folder / 'control.json')], 'cwd': str(folder)}

def test_a_restored_server_keeps_its_switch_and_its_tool_selection(data_dir, upstream, sandbox):
    with opened(data_dir) as active:
        for name, on in (('on', True), ('off', False)):
            item = step(active, ok(active.post(SERVERS, json={'name': name, 'config': upstream}), 201), 'test')
            item = step(active, item, 'tools', {'selected_tools': ['echo']})
            assert step(active, item, 'enabled', {'enabled': on})['enabled'] is on
        ok(active.post(SERVERS, json={'name': 'untested', 'config': upstream}), 201)
        archive = backup(active, RESOURCES)
    older = edited(archive, 'mcp.yaml', lambda items: [{k: v for k, v in item.items() if k != 'tools'} for item in items])  # as before 0.35
    everything = {'echo', 'mixed', 'logical_error', 'fail'}
    expected = {'now': {'on': (True, {'echo'}), 'off': (False, {'echo'}), 'untested': (True, everything)},
                'old': dict.fromkeys(('on', 'off', 'untested'), (False, everything))}
    for label, data in (('now', archive), ('old', older)):
        with opened(sandbox / label) as active:
            done, _ = restore(active, check(active, data)[0], ['mcp'])
            assert {result for result, *_ in done.values()} == {'added'}, done
            seen = {}
            for item in ok(active.get(SERVERS))['items']:
                assert not item['enabled'] and 'restored' not in item
                tested = step(active, item, 'test')
                seen[item['name']] = (tested['enabled'], {tool['name'] for tool in tested['tools'] if tool['selected']})
                assert step(active, tested, 'test')['enabled'] is tested['enabled']  # later tests change nothing
            assert seen == expected[label]

def test_a_credential_name_used_twice_binds_neither(data_dir, sandbox):
    with opened(data_dir) as active:
        key = ok(active.post(CREDENTIALS, json={'name': 'key', 'secret': 'the right value'}), 201)
        ok(active.post(SERVERS, json={'name': 'server', 'config': {'transport': 'stdio', 'command': sys.executable, 'args': ['x'], 'env': {'TOKEN': {'credential': key['id']}}}}), 201)
        ok(active.post(APIS, json={'name': 'api', 'base_url': 'https://api.invalid', 'auth': {'type': 'bearer', 'credential_id': key['id']},
                                   'endpoints': [{'name': 'get', 'method': 'GET', 'path': '/'}]}), 201)
        archive = backup(active, RESOURCES)
    with opened(sandbox / 'other') as active:
        for secret in ('for another service', 'the right value'):
            ok(active.post(CREDENTIALS, json={'name': 'key', 'secret': secret}), 201)
        done, _ = restore(active, check(active, archive)[0], RESOURCES)
        assert done[('mcp', 'server')][0::2] == ('added', ('TOKEN',)) and done[('api', 'api')][0] == 'refused' and 'key' in done[('api', 'api')][1], done
        assert 'env' not in ok(active.get(SERVERS))['items'][0]['config'] and ok(active.get(APIS))['items'] == []

def test_restore_moves_a_newer_database_aside_and_builds_a_new_one(data_dir, sandbox, tmp_path, capsys):
    with opened(data_dir) as active:
        entry(active, 'Lanternfish caching', 'lanternfish')
        (archive := tmp_path / 'superme-backup-20261209-120000.zip').write_bytes(backup(active))
    other = sandbox / 'newer'
    with opened(other) as active:
        entry(active, 'Written by the newer one', 'ownword')
        ok(active.post(CREDENTIALS, json={'name': 'kept aside', 'secret': 'x'}), 201)
        token = check(active, archive.read_bytes())[0]
        restore(active, token, DATA)  # chosen in Settings, then this older Superme starts
    with sqlite3.connect(database(other)) as db:
        db.execute('PRAGMA user_version = 99')
        db.execute('ALTER TABLE memory_entries ADD COLUMN later TEXT')
    held = database(other).read_bytes()
    from superme.core.backup import RestoreError
    with pytest.raises(RestoreError, match='newer Superme'):
        apply(other)  # never at a start: only when the user asks on the command line
    assert database(other).read_bytes() == held
    (broken := tmp_path / 'broken.zip').write_bytes(b'not a backup')
    assert cli(other, broken) == 1 and database(other).read_bytes() == held
    capsys.readouterr()
    assert cli(other, archive) == 0
    [aside] = (other / 'backups').glob('pre-restore-*')
    assert (aside / 'state/superme.sqlite').read_bytes() == held and str(aside) in capsys.readouterr().out
    assert rows(database(other)) == rows(database(data_dir))
    with opened(other) as active:
        assert found(active, 'lanternfish') == ['Lanternfish caching'] and found(active, 'ownword') == []

def test_a_failed_rebuild_puts_the_newer_database_back(data_dir, tmp_path, monkeypatch):
    with opened(data_dir) as active:
        entry(active, 'Lanternfish caching', 'lanternfish')
        (archive := tmp_path / 'superme-backup-20261209-120000.zip').write_bytes(backup(active))
    with sqlite3.connect(database(data_dir)) as db:
        db.execute('PRAGMA user_version = 99')
    held = database(data_dir).read_bytes()
    from superme.core import backup as module
    def fail(paths, sources):
        paths.database.write_bytes(b'half a database')
        raise OSError
    monkeypatch.setattr(module, '_transplant', fail)
    assert cli(data_dir, archive) == 1
    assert database(data_dir).read_bytes() == held and list((data_dir / 'backups').glob('pre-restore-*')) == []

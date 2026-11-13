"""Frozen lifecycle acceptance: enable/disable CAS, reimport, delete, content, restart, generic projection, strict payloads."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
import shutil
import socket
import sqlite3
import subprocess
from uuid import uuid4

from fastapi.testclient import TestClient

from .fixtures import BODY, FILES, skill_md
from .helpers import BASE, content, copy_of, error, get, imported, listed, tree, write

def test_enable_disable_with_version_cas(client, data_dir, skills):
    item = imported(client, data_dir, skills.demo)
    on = write(client, item, 'enabled', {'enabled': True})
    assert on['enabled'] and on['status'] == 'ready' and on['version'] == 2 and on['imported_at'] == item['imported_at']
    assert {**on, 'enabled': False, 'status': 'stopped', 'version': 1, 'updated_at': item['updated_at']} == item
    error(client.put(f"{BASE}/{item['id']}/enabled", json={'expected_version': 1, 'enabled': False}), 409, 'version_conflict')
    assert get(client, item) == on and client.get(BASE).json() == {'items': [on]}
    off = write(client, on, 'enabled', {'enabled': False})
    assert not off['enabled'] and off['status'] == 'stopped' and off['version'] == 3
    assert tree(copy_of(data_dir, off)) == tree(skills.demo)

def test_reimport_updates_copy_and_keeps_id_and_enabled(client, data_dir, skills):
    item = write(client, imported(client, data_dir, skills.demo), 'enabled', {'enabled': True})
    text = skill_md('demo-skill', 'Second description') + 'more body\n'
    (skills.demo / 'SKILL.md').write_text(text, encoding='utf-8')
    (skills.demo / 'assets/sub/new.txt').write_bytes(b'added later\n')
    (skills.demo / 'scripts/run.py').unlink()
    again = write(client, item, 'reimport')
    assert again['id'] == item['id'] and again['enabled'] and again['status'] == 'ready' and again['version'] == 3
    assert again['description'] == 'Second description' and again['frontmatter']['description'] == 'Second description'
    files = tree(skills.demo)
    assert tree(copy_of(data_dir, again)) == files and 'assets/sub/new.txt' in files and 'scripts/run.py' not in files
    assert again['file_count'] == 4 and again['byte_count'] == sum(map(len, files.values())) and again['imported_at'] >= item['imported_at']
    assert content(client, again) == text and [p.name for p in (data_dir / 'skills' / item['id']).iterdir()] == ['demo-skill']
    error(client.post(f"{BASE}/{item['id']}/reimport", json={'expected_version': 2}), 409, 'version_conflict')
    assert get(client, again) == again

def test_reimport_failures_keep_copy_row_and_content_intact(client, data_dir, skills, subtests):
    item = imported(client, data_dir, skills.demo)
    before, original = tree(copy_of(data_dir, item)), content(client, item)
    for label, text, code in [('renamed', skill_md('renamed-skill'), 'skill_invalid'), ('headless', f'# gone\n{BODY}\n', 'skill_invalid'),
                              ('deleted', None, 'path_not_found')]:
        with subtests.test(case=label):
            if text is None:
                shutil.rmtree(skills.demo)
            else:
                (skills.demo / 'SKILL.md').write_text(text, encoding='utf-8')
            error(client.post(f"{BASE}/{item['id']}/reimport", json={'expected_version': 1}), 422, code, forbidden=(str(skills.root),))
            assert get(client, item) == item and tree(copy_of(data_dir, item)) == before and content(client, item) == original
            assert [p.name for p in (data_dir / 'skills' / item['id']).iterdir()] == ['demo-skill']

def test_overlapping_reimports_leave_one_complete_copy(client, data_dir, skills):
    item = imported(client, data_dir, skills.demo)
    for index in range(400):
        (skills.demo / 'references' / f'part-{index}.md').write_bytes(b'x' * 4096)
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: client.post(f"{BASE}/{item['id']}/reimport", json={'expected_version': 1}), range(2)))
    assert sorted(r.status_code for r in responses) == [200, 409], [r.text for r in responses]
    assert tree(copy_of(data_dir, item)) == tree(skills.demo) and content(client, item) == (skills.demo / 'SKILL.md').read_text()
    assert [p.name for p in (data_dir / 'skills').iterdir()] == [item['id']] and get(client, item)['file_count'] == len(tree(skills.demo))

def test_delete_removes_row_and_directory_but_never_the_source(client, data_dir, skills):
    item = imported(client, data_dir, skills.demo)
    url = f"{BASE}/{item['id']}"
    error(client.delete(url, params={'expected_version': 2}), 409, 'version_conflict')
    assert get(client, item) == item and copy_of(data_dir, item).is_dir()
    assert client.delete(url, params={'expected_version': 1}).status_code == 204
    assert not (data_dir / 'skills' / item['id']).exists() and tree(skills.demo) == {'SKILL.md': skill_md('demo-skill').encode(), **FILES}
    assert client.get(BASE).json() == {'items': []} and client.get('/api/v1/resources').json() == {'items': []}
    for response in [client.get(url), client.get(url + '/content'), client.post(url + '/reimport', json={'expected_version': 1}),
                     client.put(url + '/enabled', json={'expected_version': 1, 'enabled': True}), client.delete(url, params={'expected_version': 1})]:
        error(response, 404, 'not_found')

def test_restart_restores_list_content_and_schema(app_factory, data_dir, skills):
    with TestClient(app_factory(data_dir), base_url='http://localhost') as active:
        demo = write(active, imported(active, data_dir, skills.demo), 'enabled', {'enabled': True})
        linked = imported(active, data_dir, skills.linked)
        text = content(active, demo)
    (skills.demo / 'SKILL.md').write_text('# changed after restart\n', encoding='utf-8')
    with TestClient(app_factory(data_dir), base_url='http://localhost') as active:
        assert listed(active) == [demo, linked] == listed(active, '/api/v1/resources')
        assert get(active, demo) == demo and get(active, linked) == linked and content(active, demo) == text
        assert active.get('/ready').json()['schema_version'] == 14
    with sqlite3.connect(data_dir / 'state/superme.sqlite') as db:
        assert db.execute('PRAGMA user_version').fetchone() == (14,) and db.execute('PRAGMA foreign_key_check').fetchall() == []

def test_generic_resources_project_same_dto_and_refuse_writes(client, data_dir, skills):
    item = write(client, imported(client, data_dir, skills.demo), 'enabled', {'enabled': True})
    generic = f"/api/v1/resources/{item['id']}"
    assert client.get('/api/v1/resources').json() == {'items': [item]} and client.get(generic).json() == item
    error(client.patch(generic, json={'expected_version': item['version'], 'changes': {'enabled': False}}), 409, 'managed_resource')
    error(client.delete(generic, params={'expected_version': item['version']}), 409, 'managed_resource')
    assert get(client, item) == item and copy_of(data_dir, item).is_dir()

def test_strict_payloads_cas_types_origin_and_unknown_ids(client, data_dir, skills, subtests):
    item = imported(client, data_dir, skills.demo)
    url = f"{BASE}/{item['id']}"
    bad = [('post', BASE, {}), ('post', BASE, {'path': 123}), ('post', BASE, {'path': None}), ('post', BASE, {'path': ['x']}),
           ('post', BASE, {'path': str(skills.linked), 'extra': 'NO_ECHO_SENTINEL'}), ('post', url + '/reimport', {}),
           ('post', url + '/reimport', {'expected_version': '1'}), ('post', url + '/reimport', {'expected_version': 1, 'extra': 'NO_ECHO_SENTINEL'}),
           ('put', url + '/enabled', {'expected_version': 1}), ('put', url + '/enabled', {'expected_version': 1, 'enabled': 'true'}),
           ('put', url + '/enabled', {'expected_version': 1, 'enabled': 1}), ('put', url + '/enabled', {'expected_version': 1, 'enabled': True, 'extra': 'NO_ECHO_SENTINEL'})]
    bad += [('put', url + '/enabled', {'expected_version': value, 'enabled': True}) for value in (0, -1, True, 1.5, None, '1')]
    for index, (method, target, payload) in enumerate(bad):
        with subtests.test(case=index, target=target.rsplit('/', 1)[-1]):
            error(getattr(client, method)(target, json=payload), 422, 'validation_error', forbidden=('NO_ECHO_SENTINEL', str(skills.root)))
    for params in ({}, {'expected_version': 'x'}, {'expected_version': 1.5}):
        error(client.delete(url, params=params), 422, 'validation_error')
    for header in ({'Host': 'evil.example'}, {'Origin': 'https://evil.example'}, {'Origin': 'null'}):
        error(client.post(BASE, json={'path': str(skills.linked)}, headers=header), 400 if 'Host' in header else 403, forbidden=('evil.example',))
    assert get(client, item) == item and client.get(BASE).json() == {'items': [item]}
    missing = f'{BASE}/{uuid4()}'
    for response in [client.get(missing), client.get(missing + '/content'), client.post(missing + '/reimport', json={'expected_version': 1}),
                     client.put(missing + '/enabled', json={'expected_version': 1, 'enabled': True}), client.delete(missing, params={'expected_version': 1})]:
        error(response, 404, 'not_found')

def test_no_subprocess_or_network_during_any_operation(client, data_dir, skills, monkeypatch):
    attempts = []
    def forbidden(*args, **kwargs):
        attempts.append(True)
        raise AssertionError('Skill operation touched process/network')
    for owner, name in [(subprocess, 'Popen'), (socket.socket, 'connect'), (socket, 'create_connection'), (os, 'system')]:
        monkeypatch.setattr(owner, name, forbidden)
    item = imported(client, data_dir, skills.demo)
    assert client.get(BASE).json() == {'items': [item]} and get(client, item) == item and BODY in content(client, item)
    item = write(client, write(client, item, 'enabled', {'enabled': True}), 'enabled', {'enabled': False})
    (skills.demo / 'SKILL.md').write_text(skill_md('demo-skill') + 'again\n', encoding='utf-8')
    item = write(client, item, 'reimport')
    assert content(client, item).endswith('again\n')
    assert client.delete(f"{BASE}/{item['id']}", params={'expected_version': item['version']}).status_code == 204
    assert not attempts

"""Over HTTP (TestClient) and the real fastmcp in-memory gateway: the tree rules, what agents see
and what the UI sees, PUT and PATCH errors, and a schema-12 database opened by this version."""
from __future__ import annotations

from contextlib import closing
import os
from pathlib import Path
import sqlite3

from .conftest import FIELDS, NOT_FOUND, ROOT, RUNS, agent, call, error, failed, inside, names, write

FILES = [f'outputs/{run}/a.txt' for run in RUNS] + ['outputs/new.txt']
# example: (path, hidden) -> (excluded, included), and which names directly under outputs/ agents see afterwards
STEPS = [('outputs', True, ['outputs'], [], set()), ('outputs/run1', False, ['outputs'], ['outputs/run1'], {'run1'}),
         ('outputs', True, ['outputs'], [], set()), ('outputs', False, [], [], {*RUNS, 'new.txt'})]

async def agent_view(gateway, folder='Docs'):
    """(outputs listed at the root, names in outputs/ or None when browsing it is refused, readable files, files hit by search)."""
    root = await call(gateway, 'library_browse', folder=folder)
    inner = await gateway.call_tool('library_browse', {'folder': folder, 'path': 'outputs'}, raise_on_error=False)
    assert not inner.is_error or inner.content[0].text == NOT_FOUND
    readable = []
    for path in FILES:
        result = await gateway.call_tool('library_read', {'folder': folder, 'path': path}, raise_on_error=False)
        assert not result.is_error or result.content[0].text == NOT_FOUND, path
        readable += [] if result.is_error else [path]
    hits = (await call(gateway, 'library_search', query='RUNLINE', folder=folder))['hits']
    return 'outputs' in names(root), None if inner.is_error else names(inner.structured_content), readable, sorted(h['path'] for h in hits)

def ui_view(client, folder):
    """(outputs marked at the root, outputs/ marked as browsed, {name: marked} inside outputs/, run1 and run2 files marked when read)."""
    base = f"{ROOT}/folders/{folder['id']}"
    root, inner = client.get(f'{base}/entries').json(), client.get(f'{base}/entries', params={'path': 'outputs'}).json()
    assert root['hidden'] is False
    reads = [client.get(f'{base}/read', params={'path': path}).json()['hidden'] for path in FILES[:2]]
    return next(e['hidden'] for e in root['entries'] if e['name'] == 'outputs'), inner['hidden'], {e['name']: e['hidden'] for e in inner['entries']}, reads

async def test_user_example_four_steps_for_agents_and_the_ui(client, folder, lib):
    """Hide outputs, show outputs/run1, hide outputs, show outputs; a file put into outputs/ after step 2 follows outputs."""
    async with agent(client) as gateway:
        for path, hidden, excluded, included, visible in STEPS:
            folder = write(client, folder, 'PUT', '/hidden', path=path, hidden=hidden)
            assert (folder['excluded'], folder['included']) == (excluded, included), path
            if path == 'outputs/run1':
                (lib / 'outputs/new.txt').write_text('RUNLINE new\n')
            seen = [f for f in FILES if f.split('/')[1] in visible]
            assert await agent_view(gateway) == (bool(visible), sorted(visible) or None, seen, sorted(seen)), path
            present = RUNS + ['new.txt'] * (lib / 'outputs/new.txt').exists()
            marks = {name: name not in visible for name in present}
            assert ui_view(client, folder) == (not visible, not visible, marks, [f.split('/')[1] not in visible for f in FILES[:2]]), path

async def test_the_ui_reads_what_agents_cannot_and_dot_names_stay_invisible_to_both(client, folder, lib):
    """read, file and search serve hidden items marked; dot segments stay out of both sides. a link whose target is hidden
    is hidden too (outside the list, added because it decides what agents see)."""
    os.symlink(lib / 'notes/plan.md', lib / 'shortcut.md')
    os.symlink(lib / 'notes', lib / 'alias')
    write(client, folder, 'PUT', '/hidden', path='notes', hidden=True)
    base = f"{ROOT}/folders/{folder['id']}"
    plan = client.get(f'{base}/read', params={'path': 'notes/plan.md'}).json()
    assert plan['hidden'] is True and 'NOTELINE plan' in plan['text']
    assert client.get(f'{base}/file', params={'path': 'notes/plan.md'}).content == b'NOTELINE plan\n'
    assert client.get(f'{base}/read', params={'path': 'readme.md'}).json()['hidden'] is False
    assert client.get(f'{base}/read', params={'path': 'shortcut.md'}).json()['hidden'] is True
    inner = client.get(f'{base}/entries', params={'path': 'notes'}).json()
    assert inner['hidden'] is True and [(e['name'], e['hidden']) for e in inner['entries']] == [('plan.md', True)]
    root = {e['name']: e['hidden'] for e in client.get(f'{base}/entries').json()['entries']}
    assert root['notes'] is True and root['outputs'] is False and not [name for name in root if name.startswith('.')]
    hits = client.get(f'{ROOT}/search', params={'q': 'plan', 'folder': 'Docs'}).json()['hits']
    assert {('notes/plan.md', 'name', True), ('notes/plan.md', 'line', True)} <= {(h['path'], h['kind'], h['hidden']) for h in hits}
    lines = client.get(f'{ROOT}/search', params={'q': 'LINE'}).json()['hits']
    assert ('outputs/run1/a.txt', False) in [(h['path'], h['hidden']) for h in lines]
    assert all(h['hidden'] == h['path'].startswith(('notes/', 'shortcut', 'alias/')) for h in lines + hits), lines + hits
    for path in ('.dot/secret.md', 'notes/.private.txt'):
        for endpoint in ('read', 'file'):
            error(client.get(f'{base}/{endpoint}', params={'path': path}), 404, 'not_found')
    error(client.get(f'{base}/entries', params={'path': '.dot'}), 404, 'not_found')
    assert client.get(f'{ROOT}/search', params={'q': 'DOTLINE'}).json()['hits'] == []
    async with agent(client) as gateway:
        listed = (await call(gateway, 'library_browse', folder='Docs'))['entries']
        assert names({'entries': listed}) == ['outputs', 'readme.md'] and not [e for e in listed if 'hidden' in e]
        for path in ('notes/plan.md', 'shortcut.md', 'alias/plan.md', '.dot/secret.md', 'notes/.private.txt'):
            assert await failed(gateway, 'library_read', folder='Docs', path=path) == NOT_FOUND, path
        for path in ('notes', 'alias', '.dot'):
            assert await failed(gateway, 'library_browse', folder='Docs', path=path) == NOT_FOUND, path
        found = (await call(gateway, 'library_search', query='LINE'))['hits'] + (await call(gateway, 'library_search', query='plan'))['hits']
        assert sorted(h['path'] for h in found) == sorted(FILES[:10]) and not [h for h in found if 'hidden' in h]
        assert 'hidden' not in await call(gateway, 'library_read', folder='Docs', path='readme.md')

def test_put_refuses_root_missing_dot_paths_stale_versions_and_more_than_200_rules(client, folder, lib):
    """PUT: 404 for the root, missing and dot paths, 409 for a stale version, 422 past 200 rules; nothing changes on refusal."""
    url = f"{ROOT}/folders/{folder['id']}/hidden"
    for path in ('', '.', 'missing', 'outputs/run99', '.dot', '.dot/secret.md', 'notes/.private.txt'):
        error(client.put(url, json={'expected_version': 1, 'path': path, 'hidden': True}), 404, 'not_found')
    error(client.put(url, json={'expected_version': 2, 'path': 'outputs', 'hidden': True}), 409, 'version_conflict')
    assert client.get(f'{ROOT}/folders').json()['items'] == [folder]
    many = [f'many/d{n:03d}' for n in range(201)]
    for path in many:
        (lib / path).mkdir(parents=True)
    error(client.patch(f"{ROOT}/folders/{folder['id']}", json={'expected_version': 1, 'excluded': many}), 422, 'validation_error')
    full = write(client, folder, 'PATCH', '', excluded=many[:200])
    assert sorted(full['excluded']) == many[:200] and full['included'] == []
    error(client.put(url, json={'expected_version': 2, 'path': 'outputs', 'hidden': True}), 422, 'validation_error')
    assert client.get(f'{ROOT}/folders').json()['items'] == [full]
    same = write(client, full, 'PUT', '/hidden', path='many/d000', hidden=True)
    assert sorted(same['excluded']) == many[:200] and same['included'] == []
    cleared = write(client, same, 'PUT', '/hidden', path='many', hidden=False)
    assert (cleared['excluded'], cleared['included']) == ([], [])
    assert write(client, cleared, 'PUT', '/hidden', path='outputs', hidden=True)['excluded'] == ['outputs']

async def test_patch_edits_name_description_and_rules_and_drops_redundant_ones(client, folder, lib):
    """PATCH: name and description; included is optional; redundant rules go; removing a rule changes what agents see; 422s."""
    edited = write(client, folder, 'PATCH', '', name='Shelf', description='Experiment runs')
    assert (edited['name'], edited['description'], edited['excluded'], edited['included']) == ('Shelf', 'Experiment runs', [], [])
    shown = write(client, edited, 'PATCH', '', excluded=['outputs', 'outputs/run2/'], included=['outputs/run1', 'notes'])
    assert (shown['excluded'], shown['included']) == (['outputs'], ['outputs/run1'])
    async with agent(client) as gateway:
        assert (await agent_view(gateway, 'Shelf'))[:2] == (True, ['run1'])
        dropped = write(client, shown, 'PATCH', '', included=[])
        assert (dropped['excluded'], dropped['included']) == (['outputs'], [])
        assert await agent_view(gateway, 'Shelf') == (False, None, [], [])
        restored = write(client, dropped, 'PATCH', '', excluded=[], included=['outputs/run1'])
        assert (restored['excluded'], restored['included']) == ([], [])
        assert await agent_view(gateway, 'Shelf') == (True, sorted(RUNS), FILES[:10], sorted(FILES[:10]))
    for body in ({'excluded': ['../x']}, {'excluded': ['/abs']}, {'included': ['.']}, {'included': ['']}, {'included': ['..']},
                 {'excluded': ['outputs'], 'included': ['outputs']}, {'excluded': ['outputs/'], 'included': ['outputs']}):
        error(client.patch(f"{ROOT}/folders/{folder['id']}", json={'expected_version': restored['version'], **body}), 422, 'validation_error')
    assert client.get(f'{ROOT}/folders').json()['items'] == [restored]
    error(client.post(f'{ROOT}/folders', json={'path': str(lib / 'notes'), 'included': ['plan.md']}), 422)

async def test_a_schema_12_folder_keeps_hiding_its_excluded_paths_after_migration_13(data_dir, lib):
    """Upgrade: fixtures/v12.sql is a real v0.20.0 database (see its first line); opened twice, the folder gains included=[],
    keeps excluded, agents still miss outputs/ and the UI now lists it marked."""
    from fastapi.testclient import TestClient
    from superme.app import create_app
    database = data_dir / 'state/superme.sqlite'
    database.parent.mkdir(parents=True)
    with closing(sqlite3.connect(database)) as db:
        db.executescript((Path(__file__).parent / 'fixtures/v12.sql').read_text().replace('@LIB@', os.path.realpath(lib)))
    for _ in range(2):
        with TestClient(create_app(data_dir=inside(data_dir), require_token=False, enable_new_clients=True), base_url='http://127.0.0.1:8766') as active:
            [item] = active.get(f'{ROOT}/folders').json()['items']
            assert set(item) == FIELDS and item['path'] == os.path.realpath(lib), item
            assert (item['name'], item['description'], item['excluded'], item['included'], item['version']) == ('Docs', 'Old shelf', ['outputs'], [], 1)
            async with agent(active) as gateway:
                assert await agent_view(gateway) == (False, None, [], [])
            base = f"{ROOT}/folders/{item['id']}"
            assert {e['name']: e['hidden'] for e in active.get(f'{base}/entries').json()['entries']}['outputs'] is True
            assert active.get(f'{base}/read', params={'path': FILES[0]}).json()['hidden'] is True
    with closing(sqlite3.connect(database)) as db:
        assert db.execute('PRAGMA user_version').fetchone() == (24,) and db.execute('PRAGMA integrity_check').fetchone() == ('ok',)

async def test_another_spelling_of_a_hidden_name_stays_hidden(client, folder, lib):
    """The volume takes either case and either normal form; so does the rule."""
    name = '\u1fb7'  # small alpha with perispomeni and ypogegrammeni
    (lib / name).mkdir()
    (lib / name / 'x.txt').write_text('SECRETLINE\n')
    write(client, folder, 'PUT', '/hidden', path=name, hidden=True)
    async with agent(client) as gateway:
        for other in (name, '\u1fbc\u0342', '\u0391\u0342\u0345', '\u03b1\u0342\u0345'):
            result = await gateway.call_tool('library_read', {'folder': 'Docs', 'path': f'{other}/x.txt'}, raise_on_error=False)
            assert result.is_error and result.content[0].text == NOT_FOUND, ascii(other)

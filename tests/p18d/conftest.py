"""P18d: P9's in-process app, sandbox and restore CLI, P18c's staging and start-up step, P10's MCP session (registers a client, no TCP);
paths stay in the runner's basetemp, credentials in the project MemoryKeyring, GitHub is an httpx2 MockTransport (no network)."""
from __future__ import annotations

from contextlib import closing
from datetime import date
import io
import json
import sqlite3
import sys
import zipfile

import httpx2

from p9.conftest import FOLDERS, MEMORY, SKILLS, data_dir, rebuild, restore, sandbox, sha, start, take_backup, tree  # noqa: F401
from p10.conftest import Gateway
from p14.conftest import ok
from p18c.conftest import RESTORE, STAGED, next_start, pending, upload, user_version  # noqa: F401
from p18.conftest import V13, opened as app  # noqa: F401  (the app on another data directory)
from p18b.conftest import wait_for

SIX = {'memory_entries', 'memory_history', 'memory_details', 'memory_topics', 'memory_topic_entries', 'library_folders'}  # §2
SERVERS, APIS, TOOLS, CLIENTS = '/api/v1/mcp/servers', '/api/v1/api/connections', '/api/v1/tools', '/api/v1/clients'
TOPICS, RETRIEVAL, CREDENTIALS = '/api/v1/memory/topics', '/api/v1/memory/retrieval', '/api/v1/credentials'
SECRET = 'P18D_SECRET_VALUE_5b1e'

def daily_dir(data_dir):
    return data_dir / 'backups/daily'

def zip_name(day=None):
    return f"superme-backup-{(day or date.today()).strftime('%Y%m%d')}.zip"  # §3: the local date

def todays_zip(data_dir):  # today's daily ZIP once no .partial is left
    folder = daily_dir(data_dir)
    return wait_for(lambda: (folder / zip_name()).is_file() and not list(folder.glob('*.partial')) and folder / zip_name())

def opened(archive: bytes, tmp_path):
    """-> (names, manifest, {module: connection to its SQLite file}, {name: bytes}); checks every size and sha256.
    P26 (supervisor): one file per module replaced P18d's single snapshot and resources.html."""
    bundle = zipfile.ZipFile(io.BytesIO(archive))
    manifest = json.loads(bundle.read('manifest.json'))
    assert sorted(i['path'] for i in manifest['files']) == sorted(set(bundle.namelist()) - {'manifest.json'}), manifest
    for item in manifest['files']:
        assert item['size'] == len(bundle.read(item['path'])) and item['sha256'] == sha(bundle.read(item['path'])), item
    dbs = {}
    for name in (n for n in bundle.namelist() if n.endswith('.sqlite')):
        path = tmp_path / f'snapshot-{sha(archive)[:8]}-{name}'
        path.write_bytes(bundle.read(name))
        dbs[name.removesuffix('.sqlite')] = sqlite3.connect(path)
        assert dbs[name.removesuffix('.sqlite')].execute('PRAGMA integrity_check').fetchone() == ('ok',)
    return set(bundle.namelist()), manifest, dbs, {n: bundle.read(n) for n in bundle.namelist()}

def rows(db):
    """Row counts of ordinary tables; FTS virtual tables and their shadow tables are the index, not stored records."""
    virtual = [n for (n,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND sql LIKE 'CREATE VIRTUAL%'")]
    names = [n for (n,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    return {n: db.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names if not n.startswith(tuple(virtual))}

def memory(active, title, words, details=None):
    body = {'title': title, 'approach': f'{title}: {words}', 'outcome': 'ok', 'scope': 'p18d', **({'details': details} if details else {})}
    return ok(active.post(MEMORY, json=body), 201)

def folder(active, sandbox, name):
    (sandbox / name).mkdir(exist_ok=True)
    (sandbox / name / 'a.md').write_text(f'# {name}\n')
    return ok(active.post(FOLDERS, json={'path': str(sandbox / name), 'name': name, 'description': f'{name} folder'}), 201)

def topic(active, title, entry):
    made = ok(active.post(TOPICS, json={'title': title, 'description': f'{title} page'}), 201)
    return ok(active.patch(f"{TOPICS}/{made['id']}", json={'expected_version': made['version'], 'add': [entry['id']]}))

def resources(active, sandbox, tag):
    """One MCP server, API connection, Tool, local skill and client, each named f'p18d-{kind}-{tag}'; -> the sentinels that are not names."""
    root = sandbox / f'cwd-{tag}-SENTINEL'
    (root / 'skill').mkdir(parents=True)
    hidden = {f'ARG_{tag}_SENTINEL', f'ENV_{tag}_SENTINEL', f'HEADER_{tag}_SENTINEL', f'https://url-{tag}-sentinel.invalid', str(root),
              f'MCP description {tag} SENTINEL', f'API description {tag} SENTINEL', f'Tool description {tag} SENTINEL',
              f'Skill description {tag} SENTINEL', f'SKILL_BODY_{tag}_SENTINEL', f'/endpoint-{tag}-sentinel'}
    config = {'transport': 'stdio', 'command': sys.executable, 'args': [f'ARG_{tag}_SENTINEL'], 'cwd': str(root), 'env': {'P18D': f'ENV_{tag}_SENTINEL'}}
    ok(active.post(SERVERS, json={'name': f'p18d-mcp-{tag}', 'description': f'MCP description {tag} SENTINEL', 'config': config}), 201)
    endpoint = {'name': 'chat', 'method': 'POST', 'path': f'/endpoint-{tag}-sentinel', 'description': f'API description {tag} SENTINEL',
                'capability': 'generate', 'input_schema': None, 'sample': {'input': 'hi'}, 'enabled': True}
    ok(active.post(APIS, json={'name': f'p18d-api-{tag}', 'base_url': f'https://url-{tag}-sentinel.invalid', 'auth': {'type': 'none'},
                               'headers': {'X-Static': f'HEADER_{tag}_SENTINEL'}, 'endpoints': [endpoint]}), 201)
    (root / 'tools.py').write_text('def run(text: str = "") -> str:\n    return text\n')
    ok(active.post(TOOLS, json={'name': f'p18d-tool-{tag}', 'description': f'Tool description {tag} SENTINEL',
                                'config': {'file': str(root / 'tools.py'), 'function': 'run', 'interpreter': sys.executable}}), 201)
    (root / 'skill/SKILL.md').write_text(f'---\nname: p18d-skill-{tag}\ndescription: Skill description {tag} SENTINEL\n---\nSKILL_BODY_{tag}_SENTINEL\n')
    ok(active.post(SKILLS, json={'path': str(root / 'skill')}), 201)
    Gateway(active, f'p18d-client-{tag}').tools()  # P7: the first listing registers the client (enabled here: enable_new_clients)
    return hidden

def kept(active):
    """What a restore must leave alone (§4): resources, clients and the retrieval settings, without runtime-only fields."""
    out = {path: sorted((i['id'], i['name'], i['version']) for i in ok(active.get(path))['items']) for path in (SERVERS, APIS, TOOLS, SKILLS)}
    out[CLIENTS] = sorted((i['name'], i['enabled']) for i in ok(active.get(CLIENTS))['items'])
    out[RETRIEVAL] = ok(active.get(RETRIEVAL))['ranking']
    return out

def recalled(active):
    """The memory and Library as the user sees them: entries with details, topics and history, topic pages, folders."""
    entries = ok(active.get(MEMORY, params={'limit': 200}))['items']
    full = {e['id']: (ok(active.get(f"{MEMORY}/{e['id']}")), ok(active.get(f"{MEMORY}/{e['id']}/history"))) for e in entries}
    return {'entries': full, 'topics': ok(active.get(TOPICS)), 'folders': ok(active.get(FOLDERS))}

def found(active, words):
    return [item['title'] for item in ok(active.get(MEMORY, params={'q': words}))['items']]

def github(monkeypatch):
    """Stands in for GitHub (P9): someone/kit holds one skill."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as bundle:
        bundle.writestr('kit-main/p18d-github-skill/SKILL.md', '---\nname: p18d-github-skill\ndescription: GitHub description SENTINEL\n---\n# body\n')
    real = httpx2.Client
    monkeypatch.setattr(httpx2, 'Client', lambda **options: real(transport=httpx2.MockTransport(lambda r: httpx2.Response(200, content=buffer.getvalue())),
                                                                   **options))

def copy_database(source, target):
    """A consistent copy of a live database file, as P18b's daily task made it (sqlite3 Connection.backup)."""
    with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
    return target

def staged(response, data_dir):
    """§4 flow, first half: the Settings choice is checked and staged (202; embedded, so restarting is false)."""
    assert (response.status_code, response.json()) == (202, STAGED) and pending(data_dir).exists(), response.text

def applied(data_dir):
    """§4 flow, second half: the next start applies the staged restore before the backend starts; -> what main prints."""
    printed = next_start(data_dir)
    assert not isinstance(printed, Exception) and not pending(data_dir).exists(), printed
    return printed

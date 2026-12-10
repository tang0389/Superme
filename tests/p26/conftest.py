"""P26 fixtures (contract §2-§5): the in-process app (create_app(..., require_token=False, enable_new_clients=True), a project MemoryKeyring
the test holds, TestClient), P19's Graph and P24's Wiki on the real /mcp route, P24's self-made Library in the runner's basetemp. world()
fills every module of a data directory through the existing HTTP and MCP entries: memory, a Library folder, graph, wiki, MCP servers
(stdio and remote, never started), API connections (never called), Tools (a .py written here, never run) and a skill imported from a
local folder. The backup and restore interface the contract leaves open (paths, fields, the start-up step, member names) lives in the
accessors below; adapting to the implementation touches only them."""
from __future__ import annotations

from contextlib import closing, contextmanager
import hashlib
import io
import json
import sqlite3
import sys
import zipfile

import pytest
import yaml

from superme.core.credentials import MemoryKeyring

from p11.conftest import BASE, logs, restore as cli  # noqa: F401  (cli: python -m superme --restore, in-process)
from p18d.conftest import todays_zip  # noqa: F401
from p19.conftest import FOLDERS, GRAPH, Graph, data_dir, hide, inside, items, ok, quoted, sandbox, where  # noqa: F401
from p24.conftest import Wiki, holes, lib, lk, raws, text  # noqa: F401

# --- interface accessors (supervisor's plan, not in the contract) ----------------------------------------------------------------
BACKUP, MODULES = '/api/v1/backup', '/api/v1/backup/modules'
CHECK, RESTORE = '/api/v1/backup/restore/check', '/api/v1/backup/restore'
DATA, RESOURCES = ('memory', 'library', 'graph', 'wiki'), ('mcp', 'api', 'tools', 'skills')
EVERY = DATA + RESOURCES
FILE = {'memory': 'memory.sqlite', 'library': 'library.sqlite', 'graph': 'graph.sqlite', 'wiki': 'wiki.sqlite',
        'mcp': 'mcp.yaml', 'api': 'api.yaml', 'tools': 'tools.yaml', 'skills': 'skills.yaml'}
OAUTH_SECRET = 'OAuth client secret'  # §4: the name listed for a missing OAuth client secret (adapted)
CLI_SAYS = 'Settings'  # §4: --restore says resource modules are restored only in Settings

def counts(value):  # [{key, count}] -> {key: count}
    return {item['key']: item['count'] for item in value['modules']}

def module_counts(active):
    return counts(ok(active.get(MODULES)))

def backup(active, modules=None):
    response = active.get(BACKUP, params={'modules': ','.join(modules)} if modules is not None else {})
    assert response.status_code == 200 and response.headers['content-type'].split(';')[0] == 'application/zip', response.text
    return response.content

def check(active, archive=None, copy=None, name='superme-backup-20261209-120000.zip'):
    """§4 Restore…: a daily copy or an uploaded file is checked; -> (file token, {module: count}, response text)."""
    response = active.post(CHECK, json={'copy': copy}) if copy else active.post(
        CHECK, content=archive, headers={'Content-Type': 'application/octet-stream', 'X-Filename': name})
    value = ok(response)
    return value['file'], counts(value), response.text

def restore(active, token, modules):
    """§4: -> ({(module, name): (result, reason, needs)}, response text); data modules are staged for the next start."""
    response = active.post(RESTORE, json={'file': token, 'modules': list(modules)})
    assert response.status_code in (200, 202), response.text
    rows_ = response.json()['resources']
    return {(r['module'], r['name']): (r['result'], r.get('reason') or '', tuple(sorted(r.get('needs') or ()))) for r in rows_}, response.text

def upload(active, data, name):  # P18c's old form: the raw file as the body restores every data module
    return active.post(RESTORE, content=data, headers={'Content-Type': 'application/octet-stream', 'X-Filename': name})

def pending(data_dir):
    return data_dir / 'restore-pending'

def apply(data_dir):
    """The start-up step `python -m superme` runs before the backend (in-process there is no restart); -> what it prints."""
    from superme.core.backup import apply_pending
    return apply_pending(inside(data_dir))

# --- §2 tables ---------------------------------------------------------------------------------------------------------------------
TABLES = {'memory': ('memory_entries', 'memory_history', 'memory_details', 'memory_topics', 'memory_topic_entries'),
          'library': ('library_folders',),
          'graph': ('graph_nodes', 'graph_papers', 'graph_identifiers', 'graph_relations', 'graph_attachments', 'graph_records',
                    'graph_record_links', 'graph_results', 'graph_log'),
          'wiki': ('wiki_pages', 'wiki_history')}

def database(data_dir):
    return data_dir / 'state/superme.sqlite'

def rows(path, *modules):
    """The chosen modules' §2 tables in a database file (Superme stopped), rows in a fixed order."""
    with closing(sqlite3.connect(path)) as db:
        return {t: sorted(map(repr, db.execute(f'SELECT * FROM "{t}"'))) for m in modules or DATA for t in TABLES[m]}

def memory_side(path):
    """Every memory table but the FTS ones: the module's rows plus the index state and retrieval settings."""
    with closing(sqlite3.connect(path)) as db:
        names = [n for (n,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'memory%' AND name NOT LIKE 'memory_fts%'")]
        return {n: sorted(map(repr, db.execute(f'SELECT * FROM "{n}"'))) for n in names}

def stray(path, module):
    """Tables holding rows in a module file outside that module's §2 tables (the full-text index aside)."""
    with closing(sqlite3.connect(path)) as db:
        virtual = tuple(n for (n,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND sql LIKE 'CREATE VIRTUAL%'"))
        names = [n for (n,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
        found = {n: db.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names if n not in TABLES[module] and not (virtual and n.startswith(virtual))}
    return {n: c for n, c in found.items() if c}

def names(path, table):
    with closing(sqlite3.connect(path)) as db:
        return {n for (n,) in db.execute(f'SELECT name FROM "{table}"')}

def unpacked(archive):
    """§3 ZIP -> (manifest, {member: bytes}); every member is listed in the manifest with its size and sha256."""
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        files = {n: bundle.read(n) for n in bundle.namelist()}
    manifest = json.loads(files.pop('manifest.json'))
    assert (manifest['format'], manifest['format_version']) == ('superme-backup', 2), manifest
    assert sorted(i['path'] for i in manifest['files']) == sorted(files), manifest
    for i in manifest['files']:
        assert (i['size'], i['sha256']) == (len(files[i['path']]), hashlib.sha256(files[i['path']]).hexdigest()), i
    return manifest, files

def flat(data):
    """A YAML module file read with safe_load; -> every key and scalar in it, one per line."""
    def walk(value):
        if isinstance(value, dict):
            return [s for k, v in value.items() for s in (str(k), *walk(v))]
        return [s for v in value for s in walk(v)] if isinstance(value, list) else [] if value is None else [str(value)]
    return '\n'.join(walk(yaml.safe_load(data.decode())))

# --- the app and a full data directory ---------------------------------------------------------------------------------------------
@pytest.fixture
def keyring():
    return MemoryKeyring()

@contextmanager
def opened(path, keyring=None):
    """The app on a data directory of its own (stopped between openings); the keyring is the caller's when given."""
    from fastapi.testclient import TestClient
    from superme.app import create_app
    app = create_app(data_dir=inside(path), require_token=False, enable_new_clients=True, keyring=MemoryKeyring() if keyring is None else keyring)
    with TestClient(app, base_url=BASE, raise_server_exceptions=False) as active:
        yield active

MEMORY, TOPICS, CREDENTIALS = '/api/v1/memory/entries', '/api/v1/memory/topics', '/api/v1/credentials'
SERVERS, APIS, TOOLS, SKILLS = '/api/v1/mcp/servers', '/api/v1/api/connections', '/api/v1/tools', '/api/v1/skills'
LISTS = {'mcp': SERVERS, 'api': APIS, 'tools': TOOLS, 'skills': SKILLS}
SECRETS = {'credential': 'P26_CREDENTIAL_VALUE_1a7c', 'mcp env': 'P26_MCP_ENV_SECRET_2b8d', 'mcp header': 'P26_MCP_HEADER_SECRET_3c9e',
           'oauth': 'P26_OAUTH_CLIENT_SECRET_4daf', 'tool env': 'P26_TOOL_ENV_SECRET_5eb0'}
MARK = {'memory': 'P26_MEMORY_MARK', 'library': 'P26_LIBRARY_MARK', 'graph': 'Kestrel clipping', 'wiki': 'P26_WIKI_MARK'}
DELETED = 'P26_DELETED_FOLDER_MARK'  # the description of a folder the user removed before the backup
SOURCE_MARK = 'P26_TOOL_SOURCE_MARK'  # only inside the Tool's .py (§0.3: Tools carry no code)
NAMED = {'mcp': ('p26-stdio', 'p26-keyed', 'p26-remote'), 'api': ('p26-api', 'p26-open'), 'tools': ('p26-tool', 'p26-gone'), 'skills': ('p26-skill',)}
NOTES = (f'# Notes\n{MARK["wiki"]}\n1. [clip]({lk("Raw", "rl/dapo.md")}#Clip-Higher)\n2. [pdf]({lk("Raw", "papers/dapo.pdf")}#page=1)\n'
         f'3. [grpo]({lk("Raw", "rl/grpo.md")})\n')
CLIP = quoted('Raw', 'rl/dapo.md', 'DAPO raises the upper clip range', anchor='Clip-Higher')

def entry(active, title, words, **extra):
    return ok(active.post(MEMORY, json={'title': title, 'approach': f'{title}: {words}', 'outcome': 'ok', 'scope': 'p26', **extra}), 201)

def found(active, words):
    return [item['title'] for item in ok(active.get(MEMORY, params={'q': words}))['items']]

def listing(active):
    """Resources and credentials as the user sees them: (name, version or last change) per list."""
    return {path: sorted((i['name'], i.get('version', i['updated_at'])) for i in ok(active.get(path))['items']) for path in (*LISTS.values(), CREDENTIALS)}

def world(active, lib, keyring):
    """Every module filled through the user's and an Agent's entries; -> ids the tests use."""
    first = entry(active, 'Lanternfish caching', f'lanternfish {MARK["memory"]}', details=[{'kind': 'identifier', 'value': 'arXiv:2401.00001'}])
    first = ok(active.patch(f"{MEMORY}/{first['id']}", json={'expected_version': first['version'], 'outcome': 'checked'}))  # a history row
    topic = ok(active.post(TOPICS, json={'title': 'Caching', 'description': 'Caching page'}), 201)
    ok(active.patch(f"{TOPICS}/{topic['id']}", json={'expected_version': topic['version'], 'add': [first['id']]}))
    raw = ok(active.post(FOLDERS, json={'path': str(lib / 'raw'), 'name': 'Raw', 'description': MARK['library']}), 201)
    hide(active, raw, 'private')
    gone = ok(active.post(FOLDERS, json={'path': str(lib / 'outputs'), 'name': 'Gone', 'description': DELETED}), 201)
    ok(active.delete(f"{FOLDERS}/{gone['id']}", params={'expected_version': gone['version']}), 204)
    g = Graph(active)
    technique = g.node('technique', MARK['graph'])
    relation = g.relate(technique, 'solves', g.node('problem', 'Entropy collapse', evidence=CLIP), evidence=CLIP)
    paper = g.made('paper', title='DAPO', locations=[where('Raw', 'papers/dapo.pdf')], node=technique, role='proposes')
    w = Wiki(active)
    w.create('Notes', NOTES)
    w.edit('Notes', 1, old='# Notes', new='# Notes, edited')
    own = lib.parent / 'boundary/own'  # inside the sandbox (SUPERME_WORKSPACE_ROOT), as P18d's resources
    (own / 'p26-skill/references').mkdir(parents=True)
    credential = ok(active.post(CREDENTIALS, json={'name': 'p26 key', 'secret': SECRETS['credential']}), 201)
    stdio = {'transport': 'stdio', 'command': sys.executable, 'args': ['P26_PLAIN_ARG'], 'cwd': str(own)}
    ok(active.post(SERVERS, json={'name': 'p26-stdio', 'description': 'stdio server', 'config': {
        **stdio, 'env': {'P26_MODE': 'P26_PLAIN_ENV', 'P26_TOKEN': {'secret': SECRETS['mcp env']}}}}), 201)
    ok(active.post(SERVERS, json={'name': 'p26-keyed', 'config': {**stdio, 'env': {'P26_KEYED': {'credential': credential['id']}}}}), 201)
    ok(active.post(SERVERS, json={'name': 'p26-remote', 'config': {
        'transport': 'streamable-http', 'url': 'https://mcp.p26.invalid/mcp', 'headers': {'X-Team': 'P26_PLAIN_HEADER', 'X-Api-Key': {'secret': SECRETS['mcp header']}},
        'auth': {'type': 'oauth', 'client_id': 'p26-client', 'client_secret': {'secret': SECRETS['oauth']}}}}), 201)
    endpoint = {'name': 'embed', 'method': 'POST', 'path': '/embeddings', 'description': 'P26 endpoint', 'capability': 'embed', 'input_schema': None,
                'sample': {'input': 'hello'}, 'enabled': True}
    ok(active.post(APIS, json={'name': 'p26-api', 'base_url': 'https://api.p26.invalid/v1', 'auth': {'type': 'bearer', 'credential_id': credential['id']},
                               'headers': {'X-Static': 'P26_PLAIN_HEADER'}, 'endpoints': [endpoint]}), 201)
    ok(active.post(APIS, json={'name': 'p26-open', 'base_url': 'https://open.p26.invalid', 'auth': {'type': 'none'}, 'endpoints': [endpoint]}), 201)
    for name in ('tool.py', 'gone.py'):
        (own / name).write_text(f'def run(text: str = "") -> str:\n    """{SOURCE_MARK}"""\n    return text\n')
    ok(active.post(TOOLS, json={'name': 'p26-tool', 'description': 'P26 tool', 'config': {
        'file': str(own / 'tool.py'), 'function': 'run', 'interpreter': sys.executable, 'env': {'P26_MODE': 'P26_TOOL_PLAIN', 'P26_TOKEN': {'secret': SECRETS['tool env']}}}}), 201)
    ok(active.post(TOOLS, json={'name': 'p26-gone', 'config': {'file': str(own / 'gone.py'), 'function': 'run', 'interpreter': sys.executable}}), 201)
    (own / 'p26-skill/SKILL.md').write_text('---\nname: p26-skill\ndescription: P26 skill\n---\n# p26-skill\nSkill body.\n')
    (own / 'p26-skill/references/notes.md').write_text('# notes\n')
    ok(active.post(SKILLS, json={'path': str(own / 'p26-skill')}), 201)
    assert set(SECRETS.values()) <= set(keyring._values.values())  # every route really put its value in the keyring
    return {'entry': first, 'technique': technique, 'relation': relation, 'paper': paper, 'credential': credential, 'own': own}

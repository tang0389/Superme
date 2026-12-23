from __future__ import annotations

from datetime import datetime, timedelta
import io
import json
import re
from uuid import UUID
import zipfile

CLIENTS = '/api/v1/clients'
ONBOARDING = '/api/v1/onboarding'
MEMORY = '/api/v1/memory/entries'
SKILLS = '/api/v1/skills'
MCP_URL = 'http://127.0.0.1:8766/mcp'  # http://<settings.host>:<port>/mcp with the default settings.yaml (127.0.0.1, 8766)
TOOLS = {'memory_remember', 'memory_recall', 'memory_update', 'memory_topic', 'library_browse', 'library_read', 'library_search', 'library_graph_read', 'library_graph_write', 'library_wiki_read', 'library_wiki_write', 'skill_list', 'skill_read'}  # adds the skill tools
DISABLED = 'Client is not enabled in Superme; turn it on under Clients.'  # wording
PROBE = 'p7-probe'
CLIENT_FIELDS = {'id', 'export', 'name', 'version', 'first_seen', 'last_seen', 'calls', 'enabled', 'online', 'pending'}
ONBOARDING_FIELDS = {'mcp_url', 'version', 'node_required', 'skills', 'snippets', 'skills_folder'}  # adds skills_folder
SKILL_SNIPPETS = {'claude_code_skills_commands', 'codex_skills_command'}  # one-time skills setup, no MCP address
SNIPPETS = {'codex_toml', 'codex_command', 'claude_code_command', 'claude_code_mcp_json', 'generic_http'} | SKILL_SNIPPETS  # adds generic_http
MANIFEST_FIELDS = {'manifest_version', 'name', 'version', 'description', 'author', 'server', 'compatibility', 'display_name', 'icon'}  # adds the icon
PLUGIN_FIELDS = {'name', 'version', 'description', 'author', 'interface'}  # Codex plugin format; interface carries the logo
MARKETPLACE = {'name': 'superme-local', 'interface': {'displayName': 'Superme'},
               'plugins': [{'name': 'superme', 'source': {'source': 'local', 'path': './.codex/plugins/superme'}, 'policy': {'installation': 'AVAILABLE'}, 'category': 'Productivity'}]}
EXPORTS = ('claude-desktop.mcpb', 'chatgpt-plugin.zip', 'skills.zip')
MINTED = {'claude-desktop.mcpb': 'claude-desktop', 'chatgpt-plugin.zip': 'chatgpt'}  # POST: each download carries its own token
TOKEN = re.compile(r'[0-9a-f]{64}')
FILES = {'scripts/run.py': b'print("fixture")\n', 'references/参考.md': '# 参考\n'.encode(), 'assets/sub/data.json': b'{"k": [1, 2]}\n'}

def request_id(response):
    value = response.headers['X-Request-ID']
    assert str(UUID(value)) == value
    return value

def error(response, status, code=None, forbidden=()):
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {'error'} and set(body['error']) == {'code', 'message', 'request_id'}
    assert body['error']['request_id'] == request_id(response)
    assert isinstance(body['error']['message'], str) and 0 < len(body['error']['message']) <= 240
    assert isinstance(body['error']['code'], str) and body['error']['code']
    assert code is None or body['error']['code'] == code, body
    for marker in forbidden:
        assert marker not in response.text, marker
    return body

def moment(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    assert parsed.utcoffset() == timedelta(0), value
    return parsed

def record(value):
    """Id, name ≤64 printable, version ≤32 or null, UTC stamps, non-negative calls, bool enabled; never the token's id."""
    assert set(value) == CLIENT_FIELDS and str(UUID(value['id'])) == value['id'], value
    assert isinstance(value['name'], str) and 0 < len(value['name']) <= 64 and value['name'].isprintable(), value['name']
    assert value['version'] is None or (isinstance(value['version'], str) and len(value['version']) <= 32), value['version']
    assert type(value['calls']) is int and value['calls'] >= 0 and type(value['enabled']) is bool and type(value['online']) is bool
    assert moment(value['first_seen']) <= moment(value['last_seen'])
    return value

def clients(client):
    """GET /clients as {name: record}; the contract orders the list by last_seen descending and names are unique."""
    response = client.get(CLIENTS)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {'items'}
    items = [record(value) for value in body['items']]
    assert [moment(v['last_seen']) for v in items] == sorted((moment(v['last_seen']) for v in items), reverse=True)
    assert len({v['name'] for v in items}) == len(items)
    return {v['name']: v for v in items}

def path_of(client, name):
    return f"{CLIENTS}/{clients(client)[name]['id']}"

def enabled(client, name, value):
    response = client.put(f'{path_of(client, name)}/enabled', json={'enabled': value})
    assert response.status_code == 200, response.text
    item = record(response.json())
    assert item['name'] == name and item['enabled'] is value
    return item

def forget(client, name):
    response = client.delete(path_of(client, name))
    assert response.status_code == 204, response.text
    assert response.content == b''

def agent(client, name=PROBE, version='9.9'):
    """In-memory fastmcp client whose handshake clientInfo is (name, version); fastmcp 4.1.3 reads client_info, not name."""
    from fastmcp import Client
    from mcp.types import Implementation
    return Client(client.app.state.mcp, client_info=Implementation(name=name, version=version))

def tool_error(result):
    assert result.is_error, result.structured_content
    return ''.join(block.text for block in result.content if block.type == 'text')

def onboarding(client):
    response = client.get(ONBOARDING)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == ONBOARDING_FIELDS and set(body['snippets']) == SNIPPETS, body
    assert isinstance(body['mcp_url'], str) and body['mcp_url'].endswith('/mcp') and body['node_required'] is True
    assert isinstance(body['skills'], list) and all(isinstance(name, str) for name in body['skills'])
    assert all(isinstance(text, str) and (key in SKILL_SNIPPETS or body['mcp_url'] in text) for key, text in body['snippets'].items()), body['snippets']
    return body

class Archive:
    """A zip held in memory; every member name must be relative, forward-slash only and free of '..'."""
    def __init__(self, data):
        self.zip = zipfile.ZipFile(io.BytesIO(data))
        self.names = self.zip.namelist()
        for name in self.names:
            assert name and not name.startswith('/') and '\\' not in name and ':' not in name and '..' not in name, name
        self.files = sorted(name for name in self.names if not name.endswith('/'))

    def read(self, name):
        return self.zip.read(name)

    def text(self, name):
        return self.read(name).decode('utf-8')

    def json(self, name):
        return json.loads(self.text(name))

    def under(self, prefix):
        return {name[len(prefix):]: self.read(name) for name in self.files if name.startswith(prefix)}

def download(client, filename):
    """Fetch an export: 200, application/zip, attachment with the route's file name; returns the Archive."""
    response = client.post(f'{ONBOARDING}/exports/{MINTED[filename]}') if filename in MINTED else client.get(f'{ONBOARDING}/{filename}')
    assert response.status_code == 200, response.text
    assert response.headers['content-type'].split(';')[0].strip() == 'application/zip', response.headers
    disposition = response.headers['content-disposition']  # fixes "attachment" and the format, not the file name
    assert re.match(rf'attachment;\s*filename="?[\w.-]+\.{filename.rsplit(".", 1)[1]}"?', disposition), disposition
    return Archive(response.content)

def copied(client, kind):
    """POST a copied export: its text and the token in it, which this hub accepts at /mcp."""
    response = client.post(f'{ONBOARDING}/exports/{kind}')
    assert response.status_code == 200 and set(response.json()) == {'text'}, response.text
    token, = TOKEN.findall(response.json()['text'])
    assert client.app.state.runtime.client_tokens.find(token)
    return response.json()['text'], token

def bridge(data, forbidden=()):
    """One dependency-free script, URL passed as an argument, no credentials and no machine paths inside."""
    text = data.decode('utf-8')
    assert text.strip() and MCP_URL not in text
    for marker in ('/Users/', *forbidden):
        assert marker not in text, marker
    return text

def skill_source(root, name, files=None):
    """A valid skill tree generated inside the sandbox: SKILL.md with the frontmatter plus optional nested files."""
    files = {'SKILL.md': f'---\nname: {name}\ndescription: P7 fixture skill {name}\n---\n# {name}\n\nbody of {name}\n', **(files or {})}
    for relative, data in files.items():
        target = root / name / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data if isinstance(data, bytes) else data.encode())
    return root / name

def switch(client, item, value):
    response = client.put(f"{SKILLS}/{item['id']}/enabled", json={'expected_version': item['version'], 'enabled': value})
    assert response.status_code == 200, response.text
    return response.json()

def skill(client, source, enable):
    """Import a generated source tree through the API; enable=False turns it off; returns the skill DTO."""
    response = client.post(SKILLS, json={'path': str(source)})
    assert response.status_code == 201, response.text
    item = response.json() if enable else switch(client, response.json(), False)
    assert item['enabled'] is enable and item['skill_name'] == source.name
    return item

def copy_tree(data_dir, item):
    """Relative path -> bytes of the data/skills/<id>/<name>/ copy, the only source an export may read."""
    root = data_dir / 'skills' / item['id'] / item['skill_name']
    return {str(path.relative_to(root)): path.read_bytes() for path in sorted(root.rglob('*')) if path.is_file()}

def snapshot(root):
    return {str(path.relative_to(root)): (path.stat().st_size, path.stat().st_mtime_ns) for path in root.rglob('*') if path.is_file()}

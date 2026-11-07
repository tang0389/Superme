"""Contract §2-§4: chatgpt-plugin.zip is a Codex-format plugin (no Agent Plugins $schema, no mcp.json), its .mcp.json carries the token
only in env and runs the .mcpb bridge byte for byte, and its README names .mcp.json and the update steps."""
from __future__ import annotations

import re

import superme

from p7.helpers import FILES, MARKETPLACE, MCP_URL, copy_tree, download, skill, skill_source

ROOT = '.codex/plugins/superme/'  # marketplace source.path
FIXED = ['.agents/plugins/marketplace.json', 'README.txt'] + [ROOT + name for name in
         ('.codex-plugin/plugin.json', '.mcp.json', 'assets/icon.png', 'plugin.json', 'server/bridge.mjs')]

def test_layout_and_both_manifests_are_codex_format(client, data_dir, sandbox):
    alpha = skill(client, skill_source(sandbox / 'sources', 'alpha-skill', FILES), True)
    archive = download(client, 'chatgpt-plugin.zip')
    assert archive.files == sorted(FIXED + [f'{ROOT}skills/alpha-skill/{relative}' for relative in copy_tree(data_dir, alpha)])  # no mcp.json
    marketplace = archive.json('.agents/plugins/marketplace.json')
    assert marketplace == MARKETPLACE and marketplace['plugins'][0]['source']['path'] == './' + ROOT.rstrip('/')
    manifest = archive.json(ROOT + '.codex-plugin/plugin.json')
    for name in (ROOT + '.codex-plugin/plugin.json', ROOT + 'plugin.json'):  # §2: same content, neither has a $schema
        assert 'agent-plugins' not in archive.text(name) and archive.json(name) == manifest, name
    assert {'name', 'version', 'description', 'interface'} <= set(manifest), manifest  # §2 fields; skills/ and .mcp.json by default location (supervisor, review addendum)
    assert manifest['name'] == marketplace['plugins'][0]['name'] == 'superme' and manifest['version'] == superme.__version__
    assert manifest['description'].strip() and not {'skills', 'mcpServers'} & set(manifest)
    interface = manifest['interface']
    assert set(interface) == {'displayName', 'shortDescription', 'developerName', 'category', 'composerIcon', 'logo'}, interface
    assert interface['displayName'] == 'Superme' and interface['category'] == 'Productivity'
    assert interface['shortDescription'].strip() and interface['developerName'].strip()
    assert interface['composerIcon'] == interface['logo'] == './assets/icon.png' and archive.read(ROOT + 'assets/icon.png').startswith(b'\x89PNG')
    for path in {value for value in (*manifest.values(), *interface.values()) if isinstance(value, str) and value.startswith('./')}:
        target = ROOT + path[2:]  # §4: every ./ path resolves to a file or a non-empty folder inside the plugin root
        assert any(name == target or name.startswith(target.rstrip('/') + '/') for name in archive.files), path

def test_mcp_json_carries_the_token_only_in_env_and_runs_the_mcpb_bridge(client, data_dir):
    token = (data_dir / 'config/token').read_text(encoding='utf-8').strip()  # P8b: where the exports read it
    archive = download(client, 'chatgpt-plugin.zip')
    assert archive.json(ROOT + '.mcp.json') == {'mcpServers': {'superme': {
        'command': 'node', 'args': ['server/bridge.mjs', MCP_URL], 'cwd': '.', 'env': {'SUPERME_TOKEN': token}}}}
    for name in archive.names:  # the bridge reads SUPERME_TOKEN from env, so no other member carries the token
        assert (token.encode() in archive.read(name)) is (name == ROOT + '.mcp.json'), name
    assert archive.read(ROOT + 'server/bridge.mjs') == download(client, 'claude-desktop.mcpb').read('server/bridge.mjs')

def test_readme_names_dot_mcp_json_and_the_update_steps(client):
    readme = download(client, 'chatgpt-plugin.zip').text('README.txt')
    low = readme.lower()
    assert '.mcp.json' in readme and not re.search(r'(?<![\w.])mcp\.json', readme), readme  # §3: items 3 and 5
    assert re.search(r'\bupdat', low) and re.search(r'\bre-?install', low) and 'chatgpt' in low, readme
    assert re.search(r'\bnew\b[^.\n]{0,40}\b(conversation|chat)', low) and re.search(r'\bnew\b[^.\n]{0,40}\bsession', low), readme

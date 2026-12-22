"""helpers: read <data_dir>/clients/ against the enabled skills, the onboarding info and its two new snippets, zip symlinks."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shlex
import stat

import superme
from superme.core.onboarding import DESCRIPTION  # the existing plugin description (marketplace entry)

from client_exports.conftest import PROJECT, inside  # noqa: F401
from client_exports.helpers import ONBOARDING, ONBOARDING_FIELDS, SKILLS, SNIPPETS, copy_tree

BASE = 'http://127.0.0.1:8766'
MARKET, PLUGIN = '.claude-plugin/marketplace.json', 'plugin/.claude-plugin/plugin.json'
NEW_SNIPPETS = {'claude_code_skills_commands', 'codex_skills_command'}
DELETE = re.compile(r'\b(delete|remove|rm)\b', re.I)

def folder(data_dir):
    """Relative path -> bytes under <data_dir>/clients/; plugin/skills/ always exists and nothing in it is a link (one copy per skill)."""
    root = Path(data_dir) / 'clients'
    assert (root / 'plugin/skills').is_dir() and not [p for p in root.rglob('*') if p.is_symlink()]
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob('*')) if p.is_file()}

def check(client, data_dir):
    """Exactly the two manifests plus a byte-identical copy of each enabled skill, no absolute path, no token; returns the names."""
    on = [item for item in client.get(SKILLS).json()['items'] if item['enabled']]
    files = folder(data_dir)
    manifests = {name: files.pop(name).decode() for name in (MARKET, PLUGIN)}
    assert files == {f"plugin/skills/{i['skill_name']}/{rel}": data for i in on for rel, data in copy_tree(data_dir, i).items()}
    assert json.loads(manifests[MARKET]) == {'name': 'superme-local', 'owner': {'name': 'Superme'},
                                             'plugins': [{'name': 'superme', 'source': './plugin', 'description': DESCRIPTION}]}
    plugin = json.loads(manifests[PLUGIN])
    assert plugin['name'] == 'superme' and plugin['version'] == superme.__version__ and plugin['description'].strip(), plugin
    assert 'mcpServers' not in plugin
    for text in manifests.values():
        assert not re.search(r'"\s*[/~]', text) and str(PROJECT) not in text, text
    token = client.app.state.runtime.token.encode()
    assert not any(token in data for data in folder(data_dir).values())
    return {i['skill_name'] for i in on}

def info(client):
    response = client.get(ONBOARDING)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == ONBOARDING_FIELDS | {'skills_folder'} and set(body['snippets']) == SNIPPETS | NEW_SNIPPETS, body
    return body

def snippet_paths(snippets):
    """Literals around one shell-quoted path each; returns (marketplace dir, link target) as a POSIX shell reads them."""
    lines = snippets['claude_code_skills_commands'].split('\n')
    head, prefix, suffix = 'claude plugin marketplace add ', 'mkdir -p ~/.agents/skills && ln -sfn ', ' ~/.agents/skills/superme'
    codex = snippets['codex_skills_command']
    assert len(lines) == 2 and lines[0].startswith(head) and lines[1] == 'claude plugin install superme@superme-local', lines
    assert codex.startswith(prefix) and codex.endswith(suffix), codex
    market, target = shlex.split(lines[0][len(head):]), shlex.split(codex[len(prefix):-len(suffix)])
    assert len(market) == len(target) == 1, (market, target)  # an unquoted path with a space would be two words
    return Path(market[0]), Path(target[0])

def links(archive):
    """Symlink members (Unix mode S_IFLNK) of an Archive: name -> target path."""
    return {i.filename: Path(archive.read(i.filename).decode()) for i in archive.zip.infolist() if stat.S_ISLNK(i.external_attr >> 16)}

def sentences(text):
    return re.split(r'[.!?](?=\s|$)', text)

"""A Tool's env secret reaches only its own process (Keychain, never the database, responses or log); config edits and
failed tests keep the switch; gateway names avoid MCP and built-in tools and stay stable across renames."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys

from .conftest import INHERITED, TOOLS, Gateway, add, config, failed, gone, inside, patch, source, succeed

SECRET, KEYED, PARENT = 'P10_TOOL_SECRET_SENTINEL_4b2e', 'P10_CREDENTIAL_SENTINEL_91c3', 'P10_PARENT_SECRET_SENTINEL_0f5a'
UPSTREAM = Path(__file__).resolve().parents[1] / 'mcp_servers/fixtures/upstream.py'  # the project-owned stdio server
PROBE = '''
import hashlib, os, sys

def probe():
    env = dict(os.environ)
    digest = lambda name: env.get(name) and hashlib.sha256(env.pop(name).encode()).hexdigest()
    return {'pid': os.getpid(), 'cwd': os.getcwd(), 'prefix': sys.prefix, 'token': digest('P10_TOKEN'), 'keyed': digest('P10_KEYED'), 'env': env}
'''
KEEP = '''
def first():
    return 'first'

def second():
    return 'second'
'''
sha = lambda text: hashlib.sha256(text.encode()).hexdigest()


def test_env_secret_reaches_only_its_tool_process_and_never_the_database_responses_or_log(start, sandbox, data_dir, keyring, monkeypatch):
    monkeypatch.setenv('P10_PARENT_SECRET', PARENT)  # the backend's own environment must not reach a Tool
    monkeypatch.setenv('PATH', '/usr/bin:/bin')
    monkeypatch.delenv('PYTHONDONTWRITEBYTECODE', raising=False)  # Superme sets it for a Tool; the shell running this may too
    file = source(sandbox, 'probe.py', PROBE)
    with start() as active:
        credential = active.post('/api/v1/credentials', json={'name': 'p10-key', 'secret': KEYED}).json()
        env = {'P10_TOKEN': {'secret': SECRET}, 'P10_KEYED': {'credential': credential['id']}, 'P10_PLAIN': 'plain-value'}
        item = add(active, file, 'probe', 'p10 secret', 'P10 secret probe', env=env)
        assert item['config']['env'] == {**env, 'P10_TOKEN': {'stored': True}}  # the typed secret is kept only in the Keychain
        assert any(f"tool:{item['id']}:P10_TOKEN" in '|'.join(key) for key, value in keyring._values.items() if value == SECRET)
        other = add(active, file, 'probe', 'p10 other', 'P10 plain probe')
        answers = [succeed(active, item), succeed(active, other)]
        gateway = Gateway(active)
        first, again, plain = (json.loads(gateway.call(gateway.named(name))[1]) for name in ('P10 secret probe', 'P10 secret probe', 'P10 plain probe'))
        token = (data_dir / 'config/admin-token').read_text().strip()
        visible = active.get(TOOLS).text + active.get(f"{TOOLS}/{item['id']}").text + json.dumps(answers) + ''.join(gateway.texts)
        assert active.delete(f"{TOOLS}/{item['id']}", params={'expected_version': answers[0]['version']}).status_code == 204
        assert not (data_dir / 'tools' / item['id']).exists() and (data_dir / 'tools' / other['id']).is_dir()  # its folders go too
        assert SECRET not in keyring._values.values() and KEYED in keyring._values.values()  # only the Tool's own secret goes
        assert 'P10 secret probe' not in json.dumps(gateway.tools())  # delisted at once
    assert (first['token'], first['keyed'], first['env']['P10_PLAIN']) == (sha(SECRET), sha(KEYED), 'plain-value')
    assert (plain['token'], plain['keyed'], 'P10_PLAIN' in plain['env']) == (None, None, False)  # another Tool gets none of it
    for probe, owner in ((first, item), (plain, other)):
        env = probe['env']
        path = env['PATH'].split(':')
        assert path[:2] == ['/usr/bin', '/bin'] and path[2:] == ['/opt/homebrew/bin', '/usr/local/bin', os.path.expanduser('~/.local/bin')], env['PATH']
        assert env['TMPDIR'].startswith(str(inside(data_dir) / 'tools' / owner['id'])), env['TMPDIR']
        inherited = {key for key, value in env.items() if key not in INHERITED and not re.match('__CF|LC_', key) and os.environ.get(key) == value}
        assert inherited == set() and 'P10_PARENT_SECRET' not in env and all(token not in value for value in env.values()), inherited
    assert Path(first['cwd']).resolve() == file.parent.resolve()  # cwd defaults to the folder of the .py
    assert first['prefix'] == sys.prefix  # the interpreter path runs as given (symlink not resolved), so the venv is kept
    assert first['pid'] != again['pid'] and gone(first['pid']) and gone(again['pid'])  # one process per call, gone afterwards
    assert all(marker not in visible for marker in (SECRET, KEYED, PARENT))
    stored = b''.join(path.read_bytes() for path in data_dir.rglob('*') if path.is_file())
    assert all(marker.encode() not in stored for marker in (SECRET, KEYED, PARENT))  # database, settings and hub.jsonl included


def test_config_edit_and_failed_test_keep_the_switch_and_rename_keeps_the_gateway_name(start, sandbox):
    file = source(sandbox, 'keep.py', KEEP)
    with start() as active:
        item = succeed(active, add(active, file, 'first', 'p10 keep', 'P10 keep fixture'))
        gateway = Gateway(active)
        name = gateway.named('P10 keep fixture')
        assert item['enabled'] is True and gateway.call(name) == (False, 'first')
        renamed = patch(active, item, name='p10 keep renamed', description='P10 kept fixture')
        assert renamed['tested'] is True and renamed['enabled'] is True  # name and description edits keep tested
        assert gateway.named('P10 kept fixture') == name  # the gateway name stays once made
        edited = patch(active, renamed, config=config(file, 'second'))
        assert edited['tested'] is False and edited['enabled'] is True  # a config edit clears tested, keeps the switch
        assert name not in gateway.tools() and gateway.call(name)[0]  # hidden while untested; a call by the old name is refused
        item = succeed(active, edited)
        assert item['enabled'] is True and gateway.call(name) == (False, 'second')
        file.rename(file.with_suffix('.moved'))
        item, _ = failed(active, item)
        assert item['enabled'] is True and name not in gateway.tools()  # a failed test keeps the switch, hidden meanwhile
        file.with_suffix('.moved').rename(file)
        item = succeed(active, item)
        assert item['enabled'] is True and gateway.named('P10 kept fixture') == name  # the next success brings it back
        off = active.put(f"{TOOLS}/{item['id']}/enabled", json={'expected_version': item['version'], 'enabled': False})
        assert off.status_code == 200, off.text
        assert succeed(active, off.json())['enabled'] is False and gateway.tools() == {}  # later tests keep the user's choice


def test_gateway_names_avoid_mcp_and_builtin_tools_and_stay_within_50(start, sandbox):
    root = sandbox / 'upstream'
    root.mkdir()
    shutil.copyfile(UPSTREAM, root / 'upstream.py')
    (root / 'control.json').write_text(json.dumps({'revision': 1, 'init_delay': 0, 'fail_start': False}))
    server = {'transport': 'stdio', 'command': 'python', 'args': [str(root / 'upstream.py'), str(root / 'events.jsonl'), str(root / 'control.json')],
              'cwd': str(root)}
    file = source(sandbox, 'clash.py', "def clash():\n    return 'tool side'\n")
    long = 'p10 ' + 'long' * 19  # 80 characters
    with start() as active:
        created = active.post('/api/v1/mcp/servers', json={'name': 'p10', 'config': server}).json()
        discovered = active.post(f"/api/v1/mcp/servers/{created['id']}/test", json={'expected_version': created['version']})
        assert discovered.status_code == 200 and discovered.json()['enabled'], discovered.text
        taken = next(tool['gateway_name'] for tool in discovered.json()['tools'] if tool['name'] == 'echo')
        for name in (taken, 'memory_recall', long):
            succeed(active, add(active, file, 'clash', name, f'P10 clash {name}'))
        gateway = Gateway(active)
        for name in (taken, 'memory_recall'):
            mine = gateway.named(f'P10 clash {name}')
            assert mine != name and mine.startswith(name), mine  # a clash gets a suffix; the existing tool keeps its name
            assert gateway.call(mine) == (False, 'tool side')
        assert len(gateway.named(f'P10 clash {long}')) <= 50
        error, text = gateway.call(taken, {'message': 'mcp side'})
        assert not error and 'mcp side' in text, text
        builtin = {tool['name']: tool for tool in gateway.request('tools/list', {})['result']['tools']}['memory_recall']
        assert builtin['description'] != 'P10 clash memory_recall' and 'query' in builtin['inputSchema']['properties']

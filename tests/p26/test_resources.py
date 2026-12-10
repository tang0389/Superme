"""Contract §4 resource modules, restored at once in the running Superme through the add entries: one result per item, added, skipped as
existing (never overwritten), skipped for a credential missing here (named; restoring again after the user makes it adds it and skips the
rest by name), skipped with the add entry's reason, or added with the names of the keychain values to fill in (left out of the config);
restored MCP servers, API connections and Tools are untested, a skill comes back with its files. §3 / §0.5: a value in the keychain is in
no backup file, response or log. With data and resources chosen, resources come first, data at the next start. In-process, MemoryKeyring."""
from __future__ import annotations

import sys

from superme.core.credentials import MemoryKeyring

from .conftest import (CHECK, CREDENTIALS, EVERY, LISTS, MEMORY, NAMED, OAUTH_SECRET, RESOURCES, RESTORE, SECRETS, SERVERS, apply, backup, check,
                       found, logs, ok, opened, pending, restore, todays_zip, unpacked, world)

def everything(active):
    return {(module, item['name']): item for module, path in LISTS.items() for item in ok(active.get(path))['items']}

def test_resources_are_only_added_where_missing_and_every_item_is_listed(data_dir, lib, keyring, sandbox):
    with opened(data_dir, keyring) as active:
        made = world(active, lib, keyring)
        archive, source = backup(active, RESOURCES), everything(active)
    (made['own'] / 'gone.py').unlink()  # this Tool's file is not on the other Mac
    other = sandbox / 'other'
    with opened(other, MemoryKeyring()) as active:
        mine = ok(active.post(SERVERS, json={'name': 'p26-stdio', 'config': {'transport': 'stdio', 'command': sys.executable, 'args': ['mine']}}), 201)
        token, listed, _ = check(active, archive)
        assert listed == {m: len(n) for m, n in NAMED.items()}
        first, _ = restore(active, token, RESOURCES)
        assert set(first) == {(m, n) for m, group in NAMED.items() for n in group} and not pending(other).exists(), first
        for key in (('mcp', 'p26-keyed'), ('api', 'p26-api')):
            assert first[key][0] == 'credential_missing' and 'p26 key' in first[key][1] + ' '.join(first[key][2]), first[key]
        assert first[('tools', 'p26-gone')][0] == 'refused' and first[('tools', 'p26-gone')][1].strip(), first
        assert {k: v[0] for k, v in first.items() if k[1] in ('p26-stdio', 'p26-open', 'p26-skill')} == {
            ('mcp', 'p26-stdio'): 'exists', ('api', 'p26-open'): 'added', ('skills', 'p26-skill'): 'added'}
        assert (first[('mcp', 'p26-remote')][0], first[('mcp', 'p26-remote')][2]) == ('added', tuple(sorted(('X-Api-Key', OAUTH_SECRET))))
        assert (first[('tools', 'p26-tool')][0], first[('tools', 'p26-tool')][2]) == ('added', ('P26_TOKEN',))
        credential = ok(active.post(CREDENTIALS, json={'name': 'p26 key', 'secret': 'another value here'}), 201)
        second, _ = restore(active, check(active, archive)[0], RESOURCES)  # after the user made the credential
        assert {k: v[0] for k, v in second.items()} == {**{k: 'exists' for k in first}, ('mcp', 'p26-keyed'): 'added', ('api', 'p26-api'): 'added',
                                                       ('tools', 'p26-gone'): 'refused'}, second
        restored = everything(active)
    kept = lambda item: (item['id'], item['version'], item['config'], item['description'])  # noqa: E731
    assert kept(restored[('mcp', 'p26-stdio')]) == kept(mine) and ('tools', 'p26-gone') not in restored  # the same name is never overwritten
    for key in [k for k in restored if k[0] != 'skills' and k[1] != 'p26-stdio']:
        assert restored[key]['tested'] is False and restored[key]['name'] == source[key]['name'], restored[key]
    assert all(restored[('mcp', n)]['tools'] == [] for n in ('p26-keyed', 'p26-remote'))  # tools are listed after a Test
    api, remote, tool = restored[('api', 'p26-api')], restored[('mcp', 'p26-remote')]['config'], restored[('tools', 'p26-tool')]['config']
    assert api['auth'] == {'type': 'bearer', 'credential_id': credential['id']} and api['headers'] == {'X-Static': 'P26_PLAIN_HEADER'}
    assert (api['base_url'], api['endpoints']) == (source[('api', 'p26-api')]['base_url'], source[('api', 'p26-api')]['endpoints'])
    assert restored[('mcp', 'p26-keyed')]['config']['env'] == {'P26_KEYED': {'credential': credential['id']}}
    assert (remote['url'], remote['headers'], remote['auth']) == ('https://mcp.p26.invalid/mcp', {'X-Team': 'P26_PLAIN_HEADER'}, {'type': 'oauth', 'client_id': 'p26-client'})
    assert tool == {**source[('tools', 'p26-tool')]['config'], 'env': {'P26_MODE': 'P26_TOOL_PLAIN'}}  # the secret is left to fill in
    skill = lambda item: (item['name'], item['description'], item['file_count'], item['byte_count'])  # noqa: E731
    assert skill(restored[('skills', 'p26-skill')]) == skill(source[('skills', 'p26-skill')])

def test_keychain_values_never_leave_in_a_backup_a_response_or_the_log(data_dir, lib, keyring, sandbox):
    with opened(data_dir, keyring) as active:
        world(active, lib, keyring)
        seen = [active.get('/api/v1/backup/modules').text]
        manual = backup(active)
    todays_zip(data_dir).unlink()
    with opened(data_dir, keyring):
        nightly = todays_zip(data_dir).read_bytes()
    other = sandbox / 'other'
    with opened(other, MemoryKeyring()) as active:
        checked = active.post(CHECK, content=manual, headers={'Content-Type': 'application/octet-stream', 'X-Filename': 'superme-backup-20261209-120000.zip'})
        chosen = active.post(RESTORE, json={'file': checked.json()['file'], 'modules': list(EVERY)})
        seen += [checked.text, chosen.text, *(active.get(path).text for path in (*LISTS.values(), CREDENTIALS))]
        assert chosen.status_code in (200, 202) and pending(other).exists(), chosen.text  # data at the next start
        assert {'p26-remote', 'p26-tool', 'p26-skill'} <= {k[1] for k in everything(active)} and found(active, 'lanternfish') == []  # resources first
    apply(other)
    with opened(other) as active:
        assert found(active, 'lanternfish') == ['Lanternfish caching']
        seen.append(active.get(MEMORY).text)
    members = [*unpacked(manual)[1].values(), *unpacked(nightly)[1].values()]
    written = logs(data_dir) + logs(other)
    assert written
    for route, secret in SECRETS.items():
        assert not [m for m in members if secret.encode() in m] and secret not in ''.join(seen) and secret.encode() not in written, route

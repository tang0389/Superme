"""Contract §2 / §3: Back up and the daily backup are the same ZIP (manifest with sha256, the SQLite snapshot, resources.html). Only the six
memory and Library tables hold rows; no resource name, command, address, header, path, description, client, credential, secret or token is
in the snapshot; resources.html lists the names by group under a line saying they are not restored, with a github.com link for a GitHub
skill and nothing else. The daily ZIP sits in backups/daily, the newest seven dates stay, P18b's whole copies go, one ZIP a day."""
from __future__ import annotations

import re
import zipfile

from superme.core.backup import daily
from superme.core.credentials import MemoryKeyring
from superme.core.paths import RuntimePaths

from .conftest import (CREDENTIALS, MEMORY, RESTORE, SECRET, SIX, daily_dir, folder, github, memory, ok, opened, resources, rows, take_backup,
                       todays_zip, topic, wait_for, zip_name)

GROUPS = ('MCP servers', 'API connections', 'Skills', 'Tools')  # §2, in this order
NAMES = {'MCP servers': ['p18d-mcp-now'], 'API connections': ['p18d-api-now'], 'Skills': ['p18d-skill-now', 'someone/kit'], 'Tools': ['p18d-tool-now']}  # user 2026-11-14: a set imported from a repository is listed as the repository

def test_back_up_and_the_daily_zip_hold_only_memory_and_library_and_list_the_resources(start, sandbox, data_dir, tmp_path, monkeypatch):
    github(monkeypatch)
    keyring = MemoryKeyring()
    with start(keyring=keyring) as active:
        ok(active.post(CREDENTIALS, json={'name': 'p18d-credential-SENTINEL', 'secret': SECRET}), 201)
        hidden = resources(active, sandbox, 'now')
        ok(active.post('/api/v1/skills', json={'path': 'someone/kit'}), 201)
        entry = memory(active, 'Backed up entry', 'lanternfish', details=[{'kind': 'version', 'subject': 'torch', 'version': '2.1'}])
        entry = ok(active.patch(f"{MEMORY}/{entry['id']}", json={'expected_version': entry['version'], 'outcome': 'edited'}))  # a history row
        topic(active, 'Backups', entry)
        folder(active, sandbox, 'Docs')
        manual = take_backup(active).content
    todays_zip(data_dir).unlink()  # the first start's daily ZIP predates the writes; the next start makes one after them
    with start(keyring=keyring):
        nightly = todays_zip(data_dir).read_bytes()
    token = (data_dir / 'config/token').read_text().strip() if (data_dir / 'config/token').exists() else SECRET
    never = hidden | {'p18d-client-now', 'p18d-credential-SENTINEL', SECRET, token, 'GitHub description SENTINEL'}
    names = {name for group in NAMES.values() for name in group}
    for archive in (manual, nightly):
        files, manifest, db, html, contents = opened(archive, tmp_path)
        assert files == {'manifest.json', 'state/superme.sqlite', 'resources.html'}, files  # no settings.yaml, skill files, token or logs
        assert manifest['schema_version'] == db.execute('PRAGMA user_version').fetchone()[0], manifest
        counts = rows(db)
        assert SIX <= set(counts) and all(counts[n] for n in SIX) and {n: c for n, c in counts.items() if c and n not in SIX} == {}, counts
        assert [s for s in sorted(names | never) if s.encode() in contents['state/superme.sqlite']] == []  # VACUUMed: nothing left behind
        assert [s for s in sorted(never) if any(s.encode() in data for data in contents.values())] == [] and str(sandbox) not in html
        order = [' '.join(t.split()) for t in re.split(r'<[^>]*>', html) if t.strip()]
        links = re.findall(r'href="([^"]*)"', html)
        heads = [order.index(group) for group in GROUPS]
        assert heads == sorted(heads) and re.search(r'(?i)not\b.{0,20}\brestored', ' '.join(order[:heads[0]])), order  # the line above the list
        for group, end in zip(GROUPS, [*heads[1:], len(order)]):
            for name in NAMES[group]:
                assert heads[GROUPS.index(group)] < next(i for i, text in enumerate(order) if name in text) < end, (group, name, order)
        assert re.search(r'<(title|h1)[^>]*>[^<]*\d{1,2}:\d{2}', html), html  # the title has the time
        assert links and all(link.startswith('https://github.com/someone/kit') for link in links), links

OLD = [f'superme-backup-2025010{d}.zip' for d in range(1, 10)]
ALIKE = ['superme-backup-2025010.zip', 'superme-backup-20250101.zip.txt', 'superme-backup-2025-01-01.zip', 'copy-superme-backup-20250101.zip', 'notes.txt']
BAKS = [f'superme.sqlite.bak.2025010{d}' for d in (1, 2, 3)]  # P18b's whole copies (they hold the resource configuration)
NEAR = ['superme.sqlite.backup', 'notes.txt']

def test_the_daily_zip_sits_in_backups_daily_keeps_seven_dates_and_removes_the_whole_copies(start, data_dir):
    folder_, state = daily_dir(data_dir), data_dir / 'state'
    folder_.mkdir(parents=True)
    state.mkdir()
    for path in [*(folder_ / n for n in [*OLD, *ALIKE]), *(state / n for n in [*BAKS, *NEAR])]:
        path.write_bytes(path.name.encode() * 3)
    dated = lambda: sorted(p.name for p in folder_.iterdir() if re.fullmatch(r'superme-backup-\d{8}\.zip', p.name))  # noqa: E731
    with start() as active:
        made = todays_zip(data_dir)
        wait_for(lambda: len(dated()) <= 7 and not any((state / n).exists() for n in BAKS), 10)
        listed = ok(active.get(RESTORE))
    assert dated() == sorted([*OLD[3:], zip_name()]) and zipfile.is_zipfile(made) and not list(folder_.glob('*.partial'))
    assert {p.name: p.read_bytes() for p in folder_.iterdir() if p.name in ALIKE} == {n: n.encode() * 3 for n in ALIKE}
    assert sorted(p.name for p in state.iterdir() if 'bak' in p.name) == [] and all((state / n).read_bytes() == n.encode() * 3 for n in NEAR)
    assert list(listed) == ['copies'] and [c['name'] for c in listed['copies']] == [zip_name(), *reversed(OLD[3:])], listed  # newest first
    for copy in listed['copies']:
        assert ''.join(filter(str.isdigit, copy['date']))[:8] == copy['name'][15:23] and copy['size'] == (folder_ / copy['name']).stat().st_size, copy
    seen = made.stat()
    with start():  # same day: the start's check and the next hourly one leave today's ZIP as it is
        daily(RuntimePaths.from_data_dir(data_dir))
    assert dated() == sorted([*OLD[3:], zip_name()]) and (made.stat().st_ino, made.stat().st_mtime_ns) == (seen.st_ino, seen.st_mtime_ns)

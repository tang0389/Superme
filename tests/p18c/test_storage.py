"""Contract §2b / §3: GET /api/v1/storage gives the four categories' sizes in bytes in contract order; clearing removes only the chosen
categories' paths and answers the new sizes; an unknown key is 422 and removes nothing; the database, daily copies, skills, clients, MCP
directories, configuration and the live log stay."""
from __future__ import annotations

from .conftest import STORAGE, todays, tree

KEYS = ['skill_downloads', 'tool_caches', 'old_logs', 'cached_images']  # v0.30.1: cached images replace restore leftovers
TOOL = 'tools/7c1f0e2a-0000-4000-8000-000000000001'
FILES = {'skill-sources/acme-skills/SKILL.md': 1000, 'skill-sources/acme-skills/refs/a.md': 24, f'{TOOL}/tmp/run.bin': 300,
         f'{TOOL}/cache/ruff/c.bin': 200, 'logs/hub.jsonl.1': 50, 'logs/hub.jsonl.2': 60, 'logs/hub.jsonl.3': 70,
         'image-cache/3f2a': 4000, 'image-cache/9b1c': 96}
KEEP = {f'{TOOL}/notes.txt': 11, 'mcp/0d2c9e3e-0000-4000-8000-000000000002/cache/c.bin': 13, 'backups/notes.txt': 17,
        'backups/pre-restore-20250101T000000Z/state/superme.sqlite': 19}
PATHS = {'skill_downloads': ('skill-sources/',), 'tool_caches': (f'{TOOL}/tmp/', f'{TOOL}/cache/'),
         'old_logs': ('logs/hub.jsonl.',), 'cached_images': ('image-cache/',)}

def sizes(**left):
    return {'items': [{'key': k, 'size': left.get(k, sum(n for p, n in FILES.items() if p.startswith(PATHS[k])))} for k in KEYS]}

def test_storage_sizes_and_clearing_only_the_chosen_categories(populated, data_dir):
    active, _, _ = populated
    todays(data_dir / 'state')
    for path, size in {**FILES, **KEEP}.items():
        (data_dir / path).parent.mkdir(parents=True, exist_ok=True)
        (data_dir / path).write_bytes(path.encode()[:1] * size)
    measured = active.get(STORAGE)
    assert (measured.status_code, measured.json()) == (200, sizes()), measured.text
    rest = lambda: tree(data_dir, skip=('logs/hub.jsonl', 'clients/'))  # noqa: E731  (the live log grows with every request)
    before = rest()
    refused = active.post(f'{STORAGE}/clear', json={'keys': ['cached_images', 'database']})
    assert refused.status_code == 422 and rest() == before and active.get(STORAGE).json() == sizes(), refused.text
    cleared = active.post(f'{STORAGE}/clear', json={'keys': KEYS[:3]})
    assert (cleared.status_code, cleared.json()) == (200, sizes(skill_downloads=0, tool_caches=0, old_logs=0)), cleared.text
    assert rest() == {p: b for p, b in before.items() if not p.startswith(sum(map(PATHS.get, KEYS[:3]), ()))}
    assert (data_dir / 'logs/hub.jsonl').is_file() and not any((data_dir / f'logs/hub.jsonl.{n}').exists() for n in (1, 2, 3))
    assert active.post(f'{STORAGE}/clear', json={'keys': ['cached_images']}).json() == sizes(**dict.fromkeys(KEYS, 0))
    after = rest()  # KEEP's look-alikes, the database, daily copies, skills, MCP directories and configuration are all still there
    assert after == {p: b for p, b in before.items() if not p.startswith(sum(PATHS.values(), ()))} and set(KEEP) <= set(after)

"""Contract §2 / §3: Back up lists the eight modules with their counts and gives a ZIP of only the chosen ones (manifest format_version 2
with every file's size and sha256, one SQLite per data module holding only that module's rows and nothing removed or belonging elsewhere,
one YAML per resource module with values as typed, credentials by name, skills with their files, Tools without code, no resources.html);
an empty or unknown choice is refused. In-process app, self-made Library and resources, MemoryKeyring."""
from __future__ import annotations

import re
from pathlib import Path

from .conftest import (BACKUP, DATA, DELETED, EVERY, FILE, MARK, NAMED, SOURCE_MARK, backup, database, flat, module_counts, opened, rows, stray,
                       unpacked, world)

def home(path):
    return '~/' + path.relative_to(Path.home()).as_posix() if path.is_relative_to(Path.home()) else str(path)


OTHER = [*MARK.values(), DELETED, *(name for group in NAMED.values() for name in group), 'p26 key']

def test_a_backup_holds_only_the_chosen_modules(data_dir, lib, keyring):
    with opened(data_dir, keyring) as active:
        made = world(active, lib, keyring)
        listed = module_counts(active)
        two, resources, whole = backup(active, ['memory', 'graph']), backup(active, ['mcp', 'api', 'tools', 'skills']), active.get(BACKUP)
        refused = [active.get(BACKUP, params={'modules': value}).status_code for value in ('', 'bogus', 'memory,bogus')]
    assert refused == [422, 422, 422] and whole.status_code == 200
    assert re.search(r'superme-backup-[^"\s;]+\.zip', whole.headers.get('content-disposition', '')), whole.headers  # §3 Download
    assert set(listed) == set(EVERY) and listed['memory'] == listed['library'] == listed['wiki'] == 1 and listed['graph'] > 0, listed
    assert {k: listed[k] for k in NAMED} == {k: len(v) for k, v in NAMED.items()}, listed  # the removed folder is not counted
    for archive, chosen in ((two, {'memory', 'graph'}), (whole.content, set(EVERY))):
        manifest, files = unpacked(archive)
        assert set(manifest['modules']) == chosen and {FILE[m] for m in chosen} <= set(files) and 'resources.html' not in files, sorted(files)
        assert set(files) - {FILE[m] for m in chosen} == ({f for f in files if f.startswith('skills/')} if 'skills' in chosen else set()), sorted(files)
        for module in chosen & set(DATA):
            (path := data_dir.parent / f'{module}-{len(chosen)}.sqlite').write_bytes(files[FILE[module]])
            assert rows(path, module) == rows(database(data_dir), module) and stray(path, module) == {}, module
            assert [s for s in OTHER if s != MARK[module] and s.encode() in files[FILE[module]]] == [], module  # nothing else, nothing removed
    manifest, files = unpacked(resources)
    assert set(manifest['modules']) == set(NAMED)
    assert set(files) == {*(FILE[m] for m in NAMED), 'skills/p26-skill/SKILL.md', 'skills/p26-skill/references/notes.md'}, sorted(files)
    assert all(files[f'skills/p26-skill/{n}'] == (made['own'] / 'p26-skill' / n).read_bytes() for n in ('SKILL.md', 'references/notes.md'))
    text = {m: flat(files[FILE[m]]) for m in NAMED}
    typed = {'mcp': ['P26_PLAIN_ARG', 'P26_PLAIN_ENV', 'P26_PLAIN_HEADER', 'https://mcp.p26.invalid/mcp', 'p26-client', 'p26 key'],
             'api': ['https://api.p26.invalid/v1', 'P26_PLAIN_HEADER', '/embeddings', 'p26 key'], 'tools': [home(made['own'] / 'tool.py'), 'run', 'P26_TOOL_PLAIN'],  # P26 addendum (supervisor): a home path travels as ~
             'skills': []}
    for module, values in typed.items():
        assert [v for v in [*NAMED[module], *values] if v not in text[module]] == [], (module, text[module])
        assert made['credential']['id'] not in text[module] and SOURCE_MARK not in text[module], module  # credentials by name; no code

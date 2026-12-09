"""§2 pages and §4 tools on the real /mcp route: the gateway lists both tools; page names (1-120 characters, none of / # [ ] | or a line
break, case ignored) and the 1 MiB limit; a read without arguments gives INDEX and the page list with sizes and editors; a page reads in
chunks of about 32 KiB through start_line; search returns lines holding every keyword (case ignored, at most 100); the three edit forms,
an anchor edit replacing exactly the lines the anchor read returns; a stale base_version is refused with the current version and nothing
is written. In-process app, self-made Library."""
from __future__ import annotations

import re

from .conftest import READ, WRITE, Wiki, following, hits, index, text, ui_history, ui_text, version

SECTIONS = '\n'.join(['# DAPO', '', 'Intro line.', '', '<a id="S1"></a>', '## Clip-Higher', 'DAPO raises the upper clip range.',
                      'Entropy stays high.', '', '<a id="S2"></a>', '## Token-level loss', 'Longer answers weigh more.', '', '## Results',
                      '| id | value |', '|---|---|', '| <a id="S167"></a>S167 | 50.0 |', '| <a id="S168"></a>S168 | 30.0 |', '', '## Notes',
                      'Closing remark.', ''])

def test_names_sizes_index_chunks_and_search(client, folders):
    w = Wiki(client)
    tools = w.agent.tools()
    assert {READ, WRITE} <= set(tools), sorted(tools)
    assert 'read-only document library' not in w.agent.initialized['instructions']  # §0 rewritten texts
    assert '[[name]] wiki link' not in tools['library_search']['description']
    for bad in ('', 'x' * 121, 'a/b', 'a#b', 'a[b', 'a]b', 'a|b', 'a\nb'):
        w.refused('create', page=bad, text='# Bad\n')
    assert w.create('GRPO', '# GRPO\n') == 1 and w.create('x' * 120, 'Longest name.\n') == 1
    w.refused('create', page='grpo', text='# Same name\n')
    big = ''.join(f'{i:06d} ' + 'a' * 1016 + '\n' for i in range(1024))  # exactly 1 MiB, 1024 distinct lines
    w.refused('create', page='Big', text=big + 'b')
    assert w.create('Big', big) == 1
    assert w.create('INDEX', '# Index\n\n- [[GRPO]]\n- [[Big]]\n') == 1
    second = Wiki(client, 'claude-code')
    assert second.edit('GRPO', 1, old='# GRPO', new='# GRPO notes') == 2
    body, rows = index(w.read())
    assert body.rstrip('\n') == '# Index\n\n- [[GRPO]]\n- [[Big]]' and set(rows) == {'INDEX', 'GRPO', 'Big', 'x' * 120}
    assert [rows[name][:2] for name in ('GRPO', 'Big')] == [(len('# GRPO notes\n'), 'claude-code'), (len(big), 'codex')]
    assert all(isinstance(row[2], str) and row[2] for row in rows.values()), rows
    chunks, value = [], w.read(page='Big')
    while True:
        chunks.append(text(value))
        if not following(value):
            break
        value = w.read(page='Big', start_line=following(value))
    assert all(16 << 10 <= len(c.encode()) <= 33 << 10 for c in chunks[:-1]) and len(chunks) >= 30, [len(c) for c in chunks]
    assert '\n'.join(chunks).rstrip('\n') == big.rstrip('\n')
    lines = [f'Entropy {i} collapse here' if i % 2 else f'entropy {i} alone' for i in range(240)]
    w.create('Search', '\n'.join(lines) + '\n')
    found = hits(w.read(search='COLLAPSE entropy'))
    assert len(found) == 100 and all(page == 'Search' and re.search('entropy', line, re.I) and 'collapse' in line for page, line in found)
    assert hits(w.read(search='longest NAME')) == [('x' * 120, 'Longest name.')]

def test_three_edit_forms_and_version_conflicts(client, folders):
    w = Wiki(client)
    v = w.create('DAPO', SECTIONS)
    s2 = text(w.read(page='DAPO', anchor='S2'))
    for n, anchor in enumerate(('S1', 'Token-level loss', 'S167')):
        full, section = ui_text(client, 'DAPO'), text(w.read(page='DAPO', anchor=anchor))
        assert full.count(section) == 1 and section.split('\n')[0] in {'<a id="S1"></a>', '## Token-level loss', '| <a id="S167"></a>S167 | 50.0 |'}
        new = f'<a id="N{n}"></a>\nReplaced {n} via {anchor}' if n < 2 else '| <a id="S167"></a>S167 | 51.0 |'
        v = w.edit('DAPO', v, anchor=anchor, text=new)
        assert ui_text(client, 'DAPO') == full.replace(section, new), anchor  # the edit range is the read range
        if n == 0:
            assert text(w.read(page='DAPO', anchor='S2')) == s2  # the next <a id> anchor survives
    assert 'S168 | 30.0' in ui_text(client, 'DAPO') and v == 4
    v = w.edit('DAPO', v, old='Closing remark.', new='Closing remark, revised.')
    for old in ('Not in the page', 'Replaced'):  # absent, and twice
        w.refused('edit', page='DAPO', base_version=v, old=old, new='x')
    before = ui_text(client, 'DAPO')
    assert 'Closing remark, revised.' in before and version(w.read(page='DAPO')) == v == 5
    for op, fields in (('edit', {'text': 'stale'}), ('edit', {'old': 'Intro line.', 'new': 'x'}), ('rename', {'new_name': 'DAPO2'}), ('delete', {})):
        error = w.refused(op, page='DAPO', base_version=v - 1, **fields)
        assert re.search(rf'\b{v}\b', error), error  # a conflict names the current version
    assert ui_text(client, 'DAPO') == before and version(w.read(page='DAPO')) == v
    v = w.edit('DAPO', v, text='# DAPO\n\nShort now.\n')
    assert ui_text(client, 'DAPO') == '# DAPO\n\nShort now.\n' and v == 6
    assert [(op, who) for _, op, who in ui_history(client, 'DAPO')] == [('edit', 'codex')] * 5 + [('create', 'codex')]

"""§3 links checked when written: every new page link, anchor and raw link must resolve (page or this page, its anchor; a file or a
directory the writing Agent can read with library_read), one refusal lists every reason, a hidden target is refused in the words of a
missing one; raw anchors, PDF pages and http(s) links are not checked; links already in the page are not checked again (§7: the user's
delete ignores backlinks). §4 rename relinks other pages (one history entry each); delete is refused while other pages link to it and
lists them; history by name follows the current page, else the latest deleted one. In-process app, self-made Library."""
from __future__ import annotations

from .conftest import Wiki, hide, history, lk, ui_delete, ui_history, ui_list, ui_text, unreadable, version

GRPO = '# GRPO\n\n<a id="adv"></a>\n## Advantages\nGroup relative.\n'

def test_new_links_are_checked_and_every_reason_is_listed(client, folders, lib):
    w = Wiki(client)
    w.create('GRPO', GRPO)
    hide(client, folders['Raw'], 'private')
    (lib / 'raw/rl/dangling.md').symlink_to(lib / 'raw/rl/nothing-here.md')
    bad = ['[[Nope]]', '[[GRPO#nowhere]]', '[g](GRPO.md#missing)', '[here](#absent)', f'[f]({lk("Raw", "rl/absent.md")})',
           f'[h]({lk("Raw", "private/kestrel.md")})', f'[d]({lk("Raw", "nodir")})', f'[u]({lk("Ghost", "x.md")})',
           f'[s]({lk("Raw", "rl/dangling.md")})', f'[p]({lk("Raw", "private")})']
    lines = [len([x for x in w.refused('create', page='DAPO', text='# DAPO\n' + '\n'.join(links) + '\n').splitlines() if x.strip()])
             for links in (bad[:1], bad)]
    assert lines[1] == lines[0] + len(bad) - 1, lines  # one refusal, one line per reason
    w.missing(page='DAPO')
    good = '\n'.join(['<a id="own"></a>', '# DAPO', '[[GRPO]] [[GRPO#adv]] [[GRPO#Advantages]] [[GRPO|the GRPO page]] [g](GRPO.md#adv)',
                      'Here [o](#own), self [[DAPO]] and [[DAPO#own]].',
                      f'[c]({lk("Raw", "rl/dapo.md")}#NoSuchAnchor) [p]({lk("Raw", "papers/dapo.pdf")}#page=99) [a]({lk("Raw", "_assets")})',
                      f'![fig]({lk("Raw", "imgs/fig1.png")}) [g](<{lk("Raw", "rl/grpo.md")}>) [s]({lk("Raw", "papers/DAPO 2025.pdf")})',
                      '[w](https://example.invalid/nowhere#x)', ''])
    value = w.write('create', page='DAPO', text=good)
    assert (version(value), unreadable(value)) == (1, []) and ui_text(client, 'DAPO') == good
    for hidden, absent in (('private/kestrel.md', 'private/qzx.md'), ('private', 'privat3')):  # a file, a directory
        said = [w.refused('edit', page='DAPO', base_version=1, old='self [[DAPO]]', new=f'self [x]({lk("Raw", path)})') for path in (hidden, absent)]
        assert said[0] == said[1].replace(absent, hidden), said  # hidden and missing read the same
    ui_delete(client, 'GRPO')  # §7: the user's delete ignores the backlinks
    (lib / 'raw/rl/grpo.md').unlink()
    value = w.write('edit', page='DAPO', base_version=1, old='# DAPO', new='# DAPO notes')
    assert (version(value), unreadable(value)) == (2, [5]), value  # existing links are not checked again; link 5 is now unreadable
    assert '[[GRPO#adv]]' in ui_text(client, 'DAPO') and [row['name'] for row in ui_list(client)] == ['DAPO']

def test_rename_relinks_other_pages_and_delete_waits_for_backlinks(client, folders):
    w = Wiki(client)
    for name, body in (('GRPO', GRPO), ('GRPO Notes', '# Notes\n'), ('Unlinked', 'No links here.\n')):
        w.create(name, body)
    dapo = '\n'.join(['# DAPO', 'Builds on [[GRPO]], see [[GRPO#adv]] and [[GRPO|the baseline]].', 'Also [adv](GRPO.md#adv) and [[GRPO Notes]].',
                      'GRPO stays a plain word here.', ''])
    w.create('DAPO', dapo)
    w.create('PPO', 'Compare [[GRPO]].\n')
    assert version(w.write('rename', page='GRPO', base_version=1, new_name='GRPO-v2')) == 2
    moved = dapo.replace('[[GRPO]]', '[[GRPO-v2]]').replace('[[GRPO#', '[[GRPO-v2#').replace('[[GRPO|', '[[GRPO-v2|').replace('(GRPO.md#', '(GRPO-v2.md#')
    assert (ui_text(client, 'DAPO'), ui_text(client, 'PPO')) == (moved, 'Compare [[GRPO-v2]].\n')
    assert [len(ui_history(client, n)) for n in ('DAPO', 'PPO', 'Unlinked', 'GRPO Notes')] == [2, 2, 1, 1]
    assert history(w.read(page='GRPO-v2', history=True))[0][:2] == [(2, 'rename', 'GRPO-v2', 'codex'), (1, 'create', 'GRPO', 'codex')]
    w.missing(page='GRPO')
    assert ui_text(client, 'GRPO-v2') == GRPO
    for name in ('dapo', 'a|b', ''):
        w.refused('rename', page='GRPO-v2', base_version=2, new_name=name)
    error = w.refused('delete', page='GRPO-v2', base_version=2)
    assert 'DAPO' in error and 'PPO' in error and 'Unlinked' not in error and 'GRPO Notes' not in error, error
    assert ui_text(client, 'GRPO-v2') == GRPO
    w.edit('PPO', 2, text='Compare nothing.\n')
    w.edit('DAPO', 2, text='# DAPO\nNo links.\n')
    w.write('delete', page='GRPO-v2', base_version=2)
    assert 'GRPO-v2' not in [row['name'] for row in ui_list(client)]
    rows, _ = history(w.read(page='GRPO-v2', history=True))  # no current page: the latest deleted one
    assert [(op, name) for _, op, name, _ in rows] == [('delete', 'GRPO-v2'), ('rename', 'GRPO-v2'), ('create', 'GRPO')], rows
    w.create('GRPO-v2', 'Second page.\n')
    assert [op for _, op, _, _ in history(w.read(page='GRPO-v2', history=True))[0]] == ['create']
    w.write('delete', page='GRPO-v2', base_version=1)
    assert [op for _, op, _, _ in history(w.read(page='GRPO-v2', history=True))[0]] == ['delete', 'create']

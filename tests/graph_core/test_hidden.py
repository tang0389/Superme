"""Hidden paths: for Agents, relations, problems and findings whose evidence location is hidden disappear, a paper
with only hidden locations disappears with its attachments, hidden pages and paper locations are left out, log records holding a hidden
location are not listed, and counts and derived lists are computed after filtering; HTTP lists everything with `hidden: true`. A location
library_read cannot read now (removed folder, deleted file, dangling link) counts as hidden for Agents; HTTP still lists it,
a removed folder's with `missing: true`."""
from __future__ import annotations

import json
import re

from .conftest import FOLDERS, GRAPH, Graph, hide, http_log, items, ok, quoted, strings, where

CLIP = 'the policy does not collapse into low entropy, which keeps exploration alive'
PRIVATE = quoted('Wiki', 'private/notes.md', 'Policy entropy drops sharply in the first hundred steps', anchor='Entropy')

def test_hidden_locations_are_filtered_for_agents_and_marked_for_the_ui(client, folders):
    g = Graph(client)
    d = g.node('direction', 'Policy optimization', pages=[where('Wiki', 'rl/grpo.md'), where('Wiki', 'private/notes.md', anchor='Entropy')])
    a, b = g.node('technique', 'DAPO'), g.node('technique', 'Clip-Cov')
    p_vis, p_hid = g.node('problem', 'Entropy collapse'), g.node('problem', 'Entropy drops early', evidence=PRIVATE)
    f_hid = g.node('finding', 'Entropy falls within a hundred steps', condition='GRPO training', evidence=PRIVATE)
    r_vis = g.relate(a, 'solves', p_vis, evidence=quoted('Wiki', 'rl/dapo.md', CLIP, anchor='Clip-Higher'))
    r_hid = g.relate(b, 'solves', p_vis, evidence=PRIVATE)
    for node in (a, b, p_vis, p_hid, f_hid):
        g.relate(node, 'belongs_to', d)
    pa_hid = g.made('paper', title='A private preprint', identifiers=[{'type': 'arxiv', 'value': '2501.00001'}], locations=[where('Wiki', 'private/notes.md')])
    pb_mix = g.made('paper', title='A mixed paper', locations=[where('Wiki', 'rl/grpo.md'), where('Wiki', 'private/notes.md')])
    g.made('attach', paper=pa_hid, node=a, role='proposes')
    g.made('attach', paper=pb_mix, node=a, role='improves')
    everything = g.everything()
    assert g.read()['counts'] == {'direction': 1, 'problem': 2, 'technique': 3, 'finding': 1, 'paper': 3, 'training_data': 0, 'evaluation': 0, 'result': 0}  # plus the fixture source; and holder
    hide(client, folders['Wiki'], 'private')
    seen = [g.read(), g.read(search='entropy'), g.read(search='private'), g.read(search='2501.00001'), g.everything()]  # no unsourced read
    assert seen[0]['counts'] == {'direction': 1, 'problem': 1, 'technique': 3, 'finding': 0, 'paper': 2, 'training_data': 0, 'evaluation': 0, 'result': 0}, seen[0]  # plus the fixture source; and holder
    assert [x['id'] for x in items(seen[1]['nodes'])] == [p_vis] and items(seen[2]['papers']) == items(seen[3]['papers']) == []
    for key, value in (('node', p_hid), ('node', f_hid), ('paper', pa_hid)):
        assert 'not found' in g.missing(**{key: value})
    pages = {key: g.read(node=key) for key in (d, a, b, p_vis)} | {pb_mix: g.read(paper=pb_mix)}
    seen += list(pages.values())
    assert [(x['folder'], x['path']) for x in pages[d]['node']['pages']] == [('Wiki', 'rl/grpo.md')]
    assert {k: sorted(x['id'] for x in items(v)) for k, v in pages[d]['derived'].items() if k in ('problems', 'findings')} == {'problems': [p_vis], 'findings': []}
    assert [x['paper']['id'] for x in items(pages[a]['papers'])] == [pb_mix] and items(pages[a]['derived']['alternatives']) == []
    assert [r['id'] for r in items(pages[p_vis]['incoming']) if r['type'] == 'solves'] == [r_vis] and [x['id'] for x in items(pages[p_vis]['derived']['solved_by'])] == [a]
    assert [r['type'] for r in items(pages[b]['outgoing'])] == ['belongs_to']
    assert [(x['folder'], x['path']) for x in pages[pb_mix]['paper']['locations']] == [('Wiki', 'rl/grpo.md')]
    shown = {x['item'] for x in seen[4]}
    assert {a, b, p_vis, r_vis} <= shown and not {d, p_hid, f_hid, r_hid, pa_hid, pb_mix} & shown, seen[4]
    assert 'private/' not in json.dumps(seen, ensure_ascii=False) and 'hidden' not in json.dumps(seen)
    ui = ok(client.get(GRAPH))
    assert ui['counts'] == {'direction': 1, 'problem': 2, 'technique': 3, 'finding': 1, 'paper': 3, 'training_data': 0, 'evaluation': 0, 'result': 0}, ui  # plus the fixture source; and holder
    assert ok(client.get(f'{GRAPH}/nodes/{p_hid}'))['node']['hidden'] is True  # no paper page; the user's node details mark the paper
    assert {x['paper']['id']: x['paper'].get('hidden', False) for x in items(ok(client.get(f'{GRAPH}/nodes/{a}'))['papers'])} == {pa_hid: True, pb_mix: False}
    assert [(x['path'], x.get('hidden', False)) for x in ok(client.get(f'{GRAPH}/nodes/{d}'))['node']['pages']] == [('rl/grpo.md', False), ('private/notes.md', True)]
    marked = {r['id']: r.get('hidden', False) for r in items(ok(client.get(f'{GRAPH}/nodes/{p_vis}'))['incoming']) if r['type'] == 'solves'}
    assert marked == {r_vis: False, r_hid: True} and {x['id'] for x in items(ok(client.get(f'{GRAPH}/search', params={'q': 'entropy'}))['nodes'])} == {p_vis, p_hid, f_hid}
    assert [x['id'] for x in http_log(client)] == [x['id'] for x in everything]
    hide(client, folders['Wiki'], 'private', hidden=False)
    assert g.read()['counts']['problem'] == 2 and len(g.everything()) == len(everything)

def test_unreadable_locations_are_hidden_from_agents_and_listed_for_the_ui(client, folders, lib):
    g = Graph(client)
    d = g.node('direction', 'GRPO variants', pages=[where('Shelf', 'survey.md'), where('Wiki', 'rl/grpo.md')])
    a, p = g.node('technique', 'Dr. GRPO'), g.node('problem', 'Length bias')
    r = g.relate(a, 'solves', p, evidence=quoted('Shelf', 'survey.md', 'Most GRPO variants change the clipping range', anchor='Variants'))
    pa = g.made('paper', title='A survey of GRPO variants', locations=[where('Shelf', 'survey.md')])
    (lib / 'Wiki/rl/entropy.md').symlink_to(lib / 'Wiki/private/notes.md')
    f = g.node('finding', 'Entropy falls within a hundred steps', condition='GRPO training',
               evidence=quoted('Wiki', 'rl/entropy.md', 'Policy entropy drops sharply in the first hundred steps', anchor='Entropy'))
    shelf = folders['Shelf']
    assert client.delete(f"{FOLDERS}/{shelf['id']}", params={'expected_version': shelf['version']}).status_code == 204
    hide(client, folders['Wiki'], 'private')
    (lib / 'Wiki/private/notes.md').unlink()  # the link now dangles
    seen = [g.read(), g.read(search='survey'), g.read(node=d), g.read(node=p), g.everything(), g.write('relation', source=a, type='solves', target=p, evidence=g.source())]  # with a source
    assert seen[0]['counts'] == {'direction': 1, 'problem': 1, 'technique': 2, 'finding': 0, 'paper': 1, 'training_data': 0, 'evaluation': 0, 'result': 0} and items(seen[1]['papers']) == []  # the fixture source; holder
    assert [(x['folder'], x['path']) for x in seen[2]['node']['pages']] == [('Wiki', 'rl/grpo.md')] and items(seen[3]['incoming']) == []
    shown = {x['item'] for x in seen[4]}
    assert {a, p} <= shown and not {d, r, pa, f} & shown, seen[4]
    assert 'not found' in g.missing(paper=pa) and 'not found' in g.missing(node=f)
    assert 'not found' in g.refused('delete', kind='relation', id=r) and 'not found' in g.refused('attach', paper=pa, node=a, role='proposes')
    assert not {'survey', 'entropy.md', 'Shelf', 'hidden', 'missing'} & {w for w in strings(seen) for w in (w, *re.split(r'[\s/]', w))}, seen
    pages = ok(client.get(f'{GRAPH}/nodes/{d}'))['node']['pages']
    assert [(x['folder'], x['path'], x.get('missing', False)) for x in pages] == [('Shelf', 'survey.md', True), ('Wiki', 'rl/grpo.md', False)], pages
    [relation] = [x for x in items(ok(client.get(f'{GRAPH}/nodes/{p}'))['incoming']) if x['type'] == 'solves']
    assert (relation['id'], relation['source_status'], relation['evidence']['location']['missing']) == (r, 'quote', True), relation
    [held] = [x['paper'] for x in items(ok(client.get(f'{GRAPH}/nodes/{g.holder}'))['papers']) if x['paper']['id'] == pa]  # in node details
    assert [(x['path'], x['missing']) for x in held['locations']] == [('survey.md', True)]
    assert ok(client.get(f'{GRAPH}/nodes/{f}'))['node']['hidden'] is True and ok(client.get(GRAPH))['counts']['paper'] == 2  # and the fixture source
    (lib / 'Other').mkdir()
    (lib / 'Other/survey.md').write_text('# Another survey\n')
    ok(client.post(FOLDERS, json={'path': str(lib / 'Other'), 'name': 'Shelf'}), 201)  # an unrelated folder takes the old name
    assert 'not found' in g.missing(paper=pa) and g.read()['counts']['paper'] == 1  # the fixture source

def test_moved_files_are_followed_by_content_and_unmatched_ones_hidden(client, folders, lib):
    """Moved or renamed unedited files are found by content; a file edited in place keeps its path while the
    quote is still in it; a quoted file moved into a hidden path stays hidden though another file takes its old path; edited and moved
    is unavailable."""
    g = Graph(client)
    a, p = g.node('technique', 'DAPO'), g.node('problem', 'Entropy collapse')
    kept = g.relate(a, 'solves', p, evidence=quoted('Wiki', 'rl/dapo.md', CLIP, anchor='Clip-Higher'))
    swapped = g.relate(a, 'based_on', g.node('technique', 'GRPO'), evidence=quoted('Wiki', 'rl/grpo.md', 'Group relative advantages replace the value model'))
    lost = g.relate(a, 'outperforms', g.node('technique', 'PPO'), condition='long RL runs', problem=p,
                    evidence=quoted('Shelf', 'survey.md', 'Most GRPO variants change the clipping range', anchor='Variants'))
    pa = g.made('paper', title='DAPO', locations=[where('Wiki', 'papers/dapo.pdf')])
    hide(client, folders['Wiki'], 'private')
    (lib / 'Wiki/papers/dapo.pdf').rename(lib / 'Shelf/DAPO 2025.pdf')
    (lib / 'Wiki/rl/dapo.md').write_text((lib / 'Wiki/rl/dapo.md').read_text() + '\n## Later\nA note added after the quote.\n')
    (lib / 'Wiki/rl/grpo.md').rename(lib / 'Wiki/private/grpo.md')
    (lib / 'Wiki/rl/grpo.md').write_text('# GRPO\n\nA different page now.\n')
    (lib / 'Shelf/old').mkdir()
    (lib / 'Shelf/old/survey.md').write_text((lib / 'Shelf/survey.md').read_text() + '\nEdited.\n')
    (lib / 'Shelf/survey.md').unlink()
    for _ in range(2):  # the second read uses what the first wrote back
        assert [(x['folder'], x['path']) for x in g.read(paper=pa)['paper']['locations']] == [('Shelf', 'DAPO 2025.pdf')]
        relations = {r['id']: r for r in items(g.read(node=a)['outgoing'])}
        assert kept in relations and not {swapped, lost} & set(relations), relations
        assert relations[kept]['evidence']['location']['path'] == 'rl/dapo.md' and 'sha256' not in json.dumps(relations)
    ui = {r['id']: r for r in items(ok(client.get(f'{GRAPH}/nodes/{a}'))['outgoing'])}
    assert (ui[swapped]['evidence']['location']['path'], ui[swapped]['hidden']) == ('private/grpo.md', True)
    assert (ui[lost]['evidence']['location'].get('missing'), ui[lost]['hidden']) == (True, True) and 'hidden' not in ui[kept]
    logs = json.dumps([g.everything(), http_log(client)])
    assert not [key for key in ('"sha256"', '"mtime"', '"folder_id"') if key in logs], logs[:300]

def test_an_agent_neither_deletes_nor_replaces_what_it_cannot_see(client, folders):
    g = Graph(client)
    shown, private = where('Wiki', 'rl/grpo.md'), where('Wiki', 'private/notes.md')
    d = g.node('direction', 'Policy optimization', pages=[shown, private])
    solves, material, free = (g.node('technique', name) for name in ('Clip-Cov', 'DAPO', 'Momentum SGD'))
    problem = g.node('problem', 'Entropy collapse')
    g.relate(solves, 'solves', problem, evidence=PRIVATE)
    secret = g.made('paper', title='A private preprint', locations=[private])
    g.made('attach', paper=secret, node=material, role='proposes')
    mixed = g.made('paper', title='A mixed paper', locations=[shown, private])
    hide(client, folders['Wiki'], 'private')
    for node in (d, solves, material, problem):
        assert 'only the user' in g.refused('delete', kind='node', id=node)
    assert 'only the user' in g.refused('delete', kind='paper', id=mixed)
    assert g.write('delete', kind='node', id=free)['status'] == 'deleted'
    g.write('node', id=d, pages=[where('Wiki', 'rl/dapo.md')])
    g.write('paper', id=mixed, locations=[])
    page = ok(client.get(f'{GRAPH}/nodes/{d}'))['node']['pages']
    assert [x['path'] for x in page] == ['rl/dapo.md', 'private/notes.md']
    assert [x['path'] for x in g.read(node=d)['node']['pages']] == ['rl/dapo.md']
    hide(client, folders['Wiki'], 'private', hidden=False)
    assert [x['path'] for x in g.read(paper=mixed)['paper']['locations']] == ['private/notes.md']
    g.write('node', id=d, pages=[])  # what it can see again, it may drop
    assert g.read(node=d)['node']['pages'] == []

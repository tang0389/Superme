"""§3 over the real /mcp route and HTTP: a problem, a finding or a relation other than belongs_to needs evidence with a paper or a verbatim
quote (a wiki sentence alone is enough); belongs_to, directions and techniques need none; an update without evidence keeps the source.
Deleting a paper takes what only it sourced (with the memberships of those nodes) into its one log record and keeps what a quote or another
paper backs, and a node another relation or paper still links (user 2026-11-16); the unsourced count, argument and endpoint are gone. At
closeout (user 2026-11-16) the UI lists every node and deletes a paper record, hidden items included, never the file; P20c (user 2026-11-16)
lists papers only in node details and by file (GET /graph/papers?folder=&path=), no longer all of them or `unlinked`.
In-process app, self-made Library in tmp_path."""
from __future__ import annotations

from .conftest import CLIP, GRAPH, Graph, items, ok, quoted, strings
from p19.conftest import hide, where

REQUIRED = 'evidence with a paper or a quote is required'

def test_problems_findings_and_relations_need_a_paper_or_a_quote_and_the_rest_do_not(client, folders):
    g = Graph(client)
    d, t1, t2 = g.node('direction', 'Policy optimization'), g.node('technique', 'DAPO'), g.node('technique', 'GRPO')
    g.relate(t1, 'belongs_to', d)
    pa = g.made('paper', title='DAPO', identifiers=[{'type': 'arxiv', 'value': '2503.14476'}])
    wiki = quoted('Wiki', 'rl/dapo.md', CLIP, anchor='Clip-Higher')
    pr = g.node('problem', 'Entropy collapse', evidence=wiki)
    fi = g.node('finding', 'Clipping keeps entropy up', condition='DAPO runs', evidence={'paper': pa})
    before = (g.read(), g.everything())
    for op, fields in (('node', {'type': 'problem', 'name': 'Reward noise'}), ('node', {'type': 'finding', 'name': 'Entropy falls early', 'condition': 'GRPO'}),
                       ('relation', {'source': t1, 'type': 'solves', 'target': pr}), ('relation', {'source': t2, 'type': 'based_on', 'target': t1}),
                       ('relation', {'source': fi, 'type': 'reveals', 'target': pr})):
        assert REQUIRED in g.refused(op, **fields), fields
    assert (g.read(), g.everything()) == before
    assert g.write('relation', source=t1, type='solves', target=pr, evidence=wiki)['relation']['source_status'] == 'quote'
    assert g.write('relation', source=t2, type='based_on', target=t1, evidence={'paper': pa})['relation']['source_status'] == 'paper'
    assert g.write('node', id=fi, description='Seen in two runs.')['status'] == 'updated' and g.read(node=fi)['node']['source'] == 'paper'
    assert g.write('node', id=pr, name='Entropy collapse in RL')['status'] == 'updated' and g.read(node=pr)['node']['source'] == 'quote'
    description = g.agent.tools()['library_graph_write']['description'].lower()
    assert 'problem, finding and every relation except belongs_to need evidence with a paper or a quote' in description, description

def test_deleting_a_paper_takes_what_only_it_sourced_and_unsourced_is_gone(client, folders):
    g = Graph(client)
    pa, qb = g.made('paper', title='DAPO'), g.made('paper', title='DeepSeekMath')
    wiki = quoted('Wiki', 'rl/dapo.md', CLIP, anchor='Clip-Higher')
    t1, t2 = g.node('technique', 'DAPO'), g.node('technique', 'GRPO')
    pr = g.node('problem', 'Entropy collapse', evidence=wiki)
    noise = g.node('problem', 'Reward noise', evidence={'paper': pa})
    fi = g.node('finding', 'Entropy falls early', condition='GRPO on Qwen2.5-7B', evidence={'paper': pa})
    inspired = g.relate(fi, 'inspires', t1, evidence={'paper': qb})  # backed by the other paper: it keeps its finding (user 2026-11-16)
    both, cited = g.relate(t1, 'solves', pr, evidence={'paper': pa, **wiki}), g.relate(t2, 'solves', pr, evidence={'paper': pa})
    other = g.relate(t2, 'causes', pr, evidence={'paper': qb})
    g.made('attach', paper=pa, node=t1, role='proposes')
    count = len(g.everything())
    assert g.write('delete', kind='paper', id=pa)['status'] == 'deleted'
    assert 'not found' in g.missing(node=noise) and g.read(node=fi)['node']['source'] == 'none'  # fi is still linked, so it stays without a source
    assert {r['id']: r['source_status'] for r in items(g.read(node=pr)['incoming'])} == {both: 'quote', other: 'paper'}
    assert [r['id'] for r in items(g.read(node=t1)['incoming'])] == [inspired] and g.read(node=pr)['node']['source'] == 'quote'
    log = g.everything()
    assert len(log) == count + 1 and (log[0]['op'], log[0]['kind'], log[0]['item']) == ('delete', 'paper', pa), log[0]
    gone = {x['id'] for x in log[0]['cascade'] if x['kind'] != 'source'}
    assert {noise, cited} <= gone and not {fi, inspired} & gone, log[0]['cascade']
    assert g.read() == {'directions': [], 'counts': {'direction': 0, 'problem': 1, 'technique': 3, 'finding': 1, 'paper': 1, 'training_data': 0, 'evaluation': 0, 'result': 0}}  # P20c: and the holder  # P21
    assert set(ok(client.get(GRAPH))) == {'directions', 'counts'} and client.get(f'{GRAPH}/unsourced').status_code == 404
    assert g.call('library_graph_read', {'unsourced': True})[0]
    pc, pe = g.made('paper', title='A note on early entropy'), g.made('paper', title='Early entropy, revisited')  # supervisor (review pre-pass): an Agent never deletes what it cannot see
    private = g.node('problem', 'Entropy drops early', evidence=quoted('Wiki', 'private/notes.md', 'Policy entropy drops sharply in the first hundred steps', anchor='Entropy'))
    spared, later = g.relate(t2, 'solves', private, evidence={'paper': pc}), g.relate(t1, 'causes', private, evidence={'paper': pe})
    hide(client, folders['Wiki'], 'private')
    assert g.write('delete', kind='paper', id=pc)['status'] == 'deleted'
    [kept] = [r for r in items(ok(client.get(f'{GRAPH}/nodes/{private}'))['incoming']) if r['id'] == spared]
    assert kept['source_status'] == 'none' and kept['evidence']['paper'] is None, kept
    # P20c (user 2026-11-16): the user no longer deletes paper records; a paper goes with the last node or relation using it
    assert later in {r['id'] for r in items(ok(client.get(f'{GRAPH}/nodes/{private}'))['incoming'])}

def test_the_user_lists_every_node_and_paper_record_and_a_paper_delete_leaves_the_file(client, folders, lib):
    g = Graph(client)  # user closeout 2026-11-16: no record stays where neither the UI nor an Agent lists it
    areas = [g.made('node', type='direction', name=f'Area {i:03d}', allow_similar=True) for i in range(201)]  # P20 listed 200 at most
    assert [x['id'] for x in ok(client.get(f'{GRAPH}/nodes', params={'type': 'direction'}))['direction']['items']] == areas
    attached, cited = g.made('paper', title='DAPO'), g.made('paper', title='DeepSeekMath')
    loose = g.made('paper', title='Unattached notes', locations=[where('Wiki', 'papers/dapo.pdf')])  # P20c: held by the fixture holder
    t = g.node('technique', 'DAPO')
    g.made('attach', paper=attached, node=t, role='proposes')
    p = g.node('problem', 'Entropy collapse', evidence={'paper': cited})
    at = {'folder': folders['Wiki']['id'], 'path': 'papers/dapo.pdf'}  # P20c: the user lists papers by file, not all of them
    listed = ok(client.get(f'{GRAPH}/papers', params=at))
    assert [(x['paper']['id'], [(u['node']['id'], u['role']) for u in x['uses']]) for x in listed['items']] == [(loose, [(g.holder, 'applies')])], listed
    pdf = (lib / 'Wiki/papers/dapo.pdf').read_bytes()
    held = next(x['attachment'] for x in items(ok(client.get(f'{GRAPH}/nodes/{g.holder}'))['papers']) if x['paper']['id'] == loose)
    assert client.delete(f'{GRAPH}/attachments/{held}').status_code == 204  # P20c (user 2026-11-16): taken off its only node, the record goes
    assert ok(client.get(f'{GRAPH}/papers', params=at))['items'] == [] and (lib / 'Wiki/papers/dapo.pdf').read_bytes() == pdf
    assert [x['paper']['id'] for x in items(ok(client.get(f'{GRAPH}/nodes/{t}'))['papers'])] == [attached]  # P20c: the others stay, in node details
    assert [x['paper']['id'] for x in ok(client.get(f'{GRAPH}/nodes/{p}'))['cited']] == [cited]
    record = ok(client.get(f'{GRAPH}/log'))['items'][0]
    assert (record['client'], record['op'], record['kind'], record['item']) == ('user', 'delete', 'attachment', held), record
    assert loose in {x['id'] for x in record['cascade'] if x['kind'] == 'paper'}, record

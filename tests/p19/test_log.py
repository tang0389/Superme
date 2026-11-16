"""Contract §3 delete and §4 edit log over the real /mcp route and HTTP DELETE: a node takes its relations, attachments and aliases; a paper
takes its attachments, identifiers and locations while items that cite it keep a quote (P20b: those it was the only source of go with it); one record per successful write
(client, op, before and after, the cascade in the same record); refusals, `exists` and `similar` leave no record; 50 per page, newest first."""
from __future__ import annotations

from .conftest import GRAPH, Graph, http_log, items, ok, quoted, strings, where

CLIP = 'the policy does not collapse into low entropy, which keeps exploration alive'

def test_deleting_a_node_takes_its_relations_attachments_and_aliases_in_one_record(client):
    g = Graph(client)
    d, u, pr = g.node('direction', 'Policy optimization'), g.node('technique', 'Proximal Policy Optimization'), g.node('problem', 'Length bias')
    t = g.node('technique', 'Group Relative Policy Optimization', aliases=['GRPO'])
    gone = [g.relate(t, 'based_on', u), g.relate(t, 'causes', pr), g.relate(t, 'belongs_to', d)]
    kept = g.relate(u, 'belongs_to', d)
    pa = g.made('paper', title='DeepSeekMath', year=2024)
    held = [a['attachment'] for a in items(g.read(paper=pa)['attachments'])]  # P20c: the fixture holder's
    gone.append(g.made('attach', paper=pa, node=t, role='proposes'))
    stays = g.made('attach', paper=pa, node=u, role='improves')
    assert g.write('delete', kind='node', id=t)['status'] == 'deleted'
    assert 'not found' in g.missing(node=t)
    assert [r['id'] for r in items(g.read(node=u)['incoming'])] == [] and [r['id'] for r in items(g.read(node=u)['outgoing'])] == [kept]
    assert items(g.read(node=pr)['incoming']) == [] and items(g.read(node=pr)['derived']['caused_by']) == []
    assert [a['attachment'] for a in items(g.read(paper=pa)['attachments'])] == [*held, stays]
    assert g.write('node', type='technique', name='GRPO')['status'] == 'created'  # the alias went with the node
    record = g.everything()[1]
    assert (record['op'], record['kind'], record['item'], record['client'], record['after']) == ('delete', 'node', t, 'codex', None), record
    assert record['before']['name'] == 'Group Relative Policy Optimization' and record['before']['aliases'] == ['GRPO'], record
    assert set(gone) <= strings(record['cascade']) and not {kept, stays, *held} & strings(record['cascade']), record['cascade']
    count = len(g.everything())
    for kind, item in (('node', t), ('relation', gone[0]), ('attachment', gone[3]), ('paper', '00000000-0000-4000-8000-000000000000'), ('folder', d)):
        g.refused('delete', kind=kind, id=item)
    assert len(g.everything()) == count

def test_deleting_a_paper_keeps_quoted_items_and_takes_the_ones_it_was_the_only_source_of(client, folders):  # P20b (user 2026-11-16)
    g = Graph(client)
    pa = g.made('paper', title='DAPO', identifiers=[{'type': 'arxiv', 'value': '2503.14476'}], locations=[where('Wiki', 'papers/dapo.pdf', pages='1')])
    pr = g.node('problem', 'Entropy collapse', evidence={'paper': pa, **quoted('Wiki', 'rl/dapo.md', CLIP, anchor='Clip-Higher')})  # P20b: keeps a quote
    t1, t2 = g.node('technique', 'Clip-Higher'), g.node('technique', 'Dynamic sampling')
    both = g.relate(t1, 'solves', pr, evidence={'paper': pa, **quoted('Wiki', 'rl/dapo.md', CLIP, anchor='Clip-Higher')})
    cited = g.relate(t2, 'solves', pr, evidence={'paper': pa})
    attached = [g.made('attach', paper=pa, node=t1, role='proposes'), g.made('attach', paper=pa, node=pr, role='evaluates')]
    assert g.write('delete', kind='paper', id=pa)['status'] == 'deleted'
    relations = {r['id']: r for r in items(g.read(node=pr)['incoming'])}
    assert {i: r['source_status'] for i, r in relations.items()} == {both: 'quote'}, relations  # P20b: `cited` went with the paper
    assert relations[both]['evidence']['paper'] is None and relations[both]['evidence']['quote'] == CLIP
    assert g.read(node=pr)['node']['source'] == 'quote' and items(g.read(node=t1)['papers']) == []
    assert 'not found' in g.missing(paper=pa)
    assert items(g.read(search='2503.14476')['papers']) == []
    [record] = g.log()['items'][:1]
    assert (record['op'], record['kind'], record['item'], record['before']['title']) == ('delete', 'paper', pa, 'DAPO'), record
    assert {*attached, cited} <= strings(record['cascade']), record['cascade']  # adapted: the record also notes the lowered sources (P20b: and `cited`)
    assert g.write('paper', title='DAPO again', identifiers=[{'type': 'arxiv', 'value': 'arXiv:2503.14476v1'}])['status'] == 'created'

def test_every_successful_write_is_one_record_with_before_and_after_and_nothing_else_is(client):
    codex, claude = Graph(client, 'codex'), Graph(client, 'claude-code')
    t = codex.node('technique', 'GRPO', description='first')
    assert claude.write('node', id=t, description='second')['status'] == 'updated'
    pr = codex.node('problem', 'Length bias')
    r = codex.relate(t, 'causes', pr)
    assert codex.write('relation', source=t, type='causes', target=pr)['status'] == 'exists'
    assert codex.write('node', type='technique', name='grpo')['status'] == 'similar'
    codex.refused('relation', source=t, type='solves', target=t)
    codex.refused('node', id=t, type='problem')
    assert client.delete(f'{GRAPH}/relations/{r}').status_code == 204 and client.delete(f'{GRAPH}/nodes/{t}').status_code == 204
    assert client.delete(f'{GRAPH}/nodes/{t}').status_code == 404 and client.delete(f'{GRAPH}/relations/{r}').status_code == 404
    records = codex.everything()
    [held] = [a['attachment'] for a in items(codex.read(paper=codex.cited)['attachments'])]  # P20c: the source is attached to the fixture holder
    assert [(x['client'], x['op'], x['kind'], x['item']) for x in records] == [
        ('user', 'delete', 'node', t), ('user', 'delete', 'relation', r), ('codex', 'create', 'relation', r), ('codex', 'create', 'node', pr),
        ('codex', 'create', 'attachment', held), ('codex', 'create', 'paper', codex.cited), ('codex', 'create', 'node', codex.holder),
        ('claude-code', 'update', 'node', t), ('codex', 'create', 'node', t)], records  # P20b: the fixture source; P20c: its holder and attachment
    assert all(set(x) == {'id', 'time', 'client', 'op', 'kind', 'item', 'before', 'after', 'cascade'} for x in records), records
    created, updated, dropped = records[8], records[7], records[1]
    assert created['before'] is None and (created['after']['name'], created['after']['description']) == ('GRPO', 'first'), created
    assert (updated['before']['description'], updated['after']['description'], updated['after']['name']) == ('first', 'second', 'GRPO'), updated
    assert dropped['after'] is None and dropped['before']['type'] == 'causes' and records[0]['before']['description'] == 'second', records[:2]
    assert [x['id'] for x in records] == sorted((x['id'] for x in records), reverse=True) and [x['time'] for x in records] == sorted((x['time'] for x in records), reverse=True)
    assert http_log(client) == records

def test_the_log_pages_by_fifty_newest_first_and_filters_by_item(client):
    g = Graph(client)
    made = [g.write('node', type='problem', name=f'Problem {n:02d} in the queue', allow_similar=True, evidence=g.source())['node']['id'] for n in range(53)]  # P20b
    t = g.node('technique', 'Target technique')
    g.write('node', id=t, description='edited once')
    g.write('node', id=made[0], description='edited too')
    first = g.log()
    assert len(first['items']) == 50 and first['next'] is not None and first['items'][0]['item'] == made[0] and first['items'][1]['item'] == t
    second = g.log(before=first['next'])
    assert len(second['items']) == 9 and second['next'] is None and second['items'][-4]['item'] == made[0], second  # P20b/P20c: holder, source, attachment oldest
    everything = first['items'] + second['items']
    assert len({x['id'] for x in everything}) == 59 and max(x['id'] for x in second['items']) < min(x['id'] for x in first['items'])
    assert [(x['op'], x['item']) for x in g.log(item=t)['items']] == [('update', t), ('create', t)]
    assert [(x['op'], x['item']) for x in g.log(item=made[0])['items']] == [('update', made[0]), ('create', made[0])]
    assert ok(client.get(f'{GRAPH}/log', params={'item': t}))['items'] == g.log(item=t)['items']
    assert ok(client.get(f'{GRAPH}/log', params={'before': first['next']})) == second

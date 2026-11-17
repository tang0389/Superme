"""Contract §2 / §3 over the real /mcp route: node fields and types, the relation table checked source → target, cycles, repeated relations
(`exists`) and near names (`similar` until allow_similar). A refused, `exists` or `similar` write changes neither the graph nor the log (§4)."""
from __future__ import annotations

from .conftest import Graph, items

COUNTS = {'direction', 'problem', 'technique', 'finding', 'paper', 'training_data', 'evaluation', 'result'}  # P21
MISSING = '00000000-0000-4000-8000-000000000000'

def state(g):
    return g.read(), g.everything()

def test_node_fields_are_checked_updates_change_only_given_fields_and_refusals_write_nothing(client):
    g, other = Graph(client, 'codex'), Graph(client, 'claude-code')
    d = g.node('direction', 'Reinforcement learning for LLMs', aliases=['RL4LLM'], description='How RL post-trains language models.')
    t = g.node('technique', 'Group Relative Policy Optimization', aliases=['GRPO', 'GRPO-v1'], kind='method', stage='post_training')
    f = g.node('finding', 'Length grows with sequence-level normalisation', condition='Qwen2.5-Math-7B, R1-Zero style training')
    p = g.node('problem', 'Entropy collapse')
    overview = g.read()
    assert set(overview) == {'directions', 'counts'} and overview['counts'] == {**dict.fromkeys(COUNTS, 0), 'direction': 1, 'problem': 1,
                                                                             'technique': 2, 'finding': 1, 'paper': 1}, overview  # P20b: no unsourced; the fixture source; P20c: holder
    before = state(g)
    [held] = [a['attachment'] for a in items(g.read(paper=g.cited)['attachments'])]  # P20c: the source is attached to the fixture holder
    assert [(r['op'], r['kind'], r['item'], r['client']) for r in before[1]] == [('create', kind, i, 'codex') for kind, i in (
        ('node', p), ('node', f), ('attachment', held), ('paper', g.cited), ('node', g.holder), ('node', t), ('node', d))]  # P20b: the fixture source comes before the first finding
    bad = [{'type': 'technique', 'name': 'x' * 121}, {'type': 'problem', 'name': ''}, {'type': 'problem', 'name': 'Many', 'aliases': [f'a{n}' for n in range(11)]},
           {'type': 'problem', 'name': 'Long alias', 'aliases': ['y' * 121]}, {'type': 'problem', 'name': 'Long text', 'description': 'z' * 1001},
           {'type': 'finding', 'name': 'No condition'}, {'type': 'finding', 'name': 'Long condition', 'condition': 'c' * 301},
           {'type': 'technique', 'name': 'Bad kind', 'kind': 'algorithm'}, {'type': 'technique', 'name': 'Bad stage', 'stage': 'pretraining'},
           {'type': 'dataset', 'name': 'Training data is phase two'}, {'type': 'evaluation', 'name': 'So is evaluation'},
           {'id': t, 'type': 'problem', 'name': 'Group Relative Policy Optimization'}, {'id': MISSING, 'description': 'Nobody'}]
    for fields in bad:  # P20b (review 2): with a source, so each is refused for its own reason
        assert 'paper or a quote' not in g.refused('node', **fields, **({'evidence': g.source()} if fields.get('type') in ('problem', 'finding') else {}))
    assert state(g) == before
    value = other.write('node', id=t, aliases=['Group RPO'], description='Drops the value model.')
    assert value['status'] == 'updated' and value['node']['id'] == t and value['node']['aliases'] == ['Group RPO'], value
    node = g.read(node=t)['node']
    assert (node['type'], node['name'], node['kind'], node['stage'], node['aliases'], node['description']) == (
        'technique', 'Group Relative Policy Optimization', 'method', 'post_training', ['Group RPO'], 'Drops the value model.'), node
    assert (node['created_by'], node['updated_by']) == ('codex', 'claude-code') and node['created_at'] <= node['updated_at'], node
    assert 'source' not in node and g.read(node=f)['node']['condition'] == 'Qwen2.5-Math-7B, R1-Zero style training'
    assert g.read(node=p)['node']['source'] == 'paper' and g.read(node=d)['node']['pages'] == []  # P20b: it cites the fixture source
    [last] = other.log()['items'][:1]
    assert (last['op'], last['client'], last['before']['aliases'], last['after']['aliases']) == ('update', 'claude-code', ['GRPO', 'GRPO-v1'], ['Group RPO'])

# (source type, relation, target type, extra fields) -> allowed; §2 "按源 → 目标校验"
ALLOWED = [('problem', 'belongs_to', 'direction', {}), ('technique', 'belongs_to', 'direction', {}), ('finding', 'belongs_to', 'direction', {}),
           ('direction2', 'belongs_to', 'direction', {}), ('technique', 'solves', 'problem', {}), ('technique2', 'causes', 'problem', {}),
           ('technique2', 'based_on', 'technique', {}), ('technique', 'uses', 'technique2', {}),
           ('technique2', 'outperforms', 'technique', {'condition': 'AIME 2024, Qwen2.5-32B', 'problem': 'problem'}),
           ('finding', 'inspires', 'technique', {}), ('finding', 'reveals', 'problem', {})]
REFUSED = [('direction', 'belongs_to', 'technique', {}), ('technique', 'belongs_to', 'problem', {}), ('problem', 'solves', 'technique', {}),
           ('technique', 'solves', 'technique2', {}), ('finding', 'solves', 'problem', {}), ('technique', 'causes', 'direction', {}),
           ('technique', 'based_on', 'problem', {}), ('direction', 'based_on', 'technique', {}), ('technique', 'uses', 'problem', {}),
           ('technique', 'outperforms', 'problem', {'condition': 'c', 'problem': 'problem'}), ('technique', 'outperforms', 'technique2', {'problem': 'problem'}),
           ('technique', 'outperforms', 'technique2', {'condition': 'AIME 2024'}), ('technique', 'outperforms', 'technique2', {'condition': 'AIME', 'problem': 'technique2'}),
           ('technique', 'outperforms', 'technique2', {'condition': 'c' * 301, 'problem': 'problem'}), ('finding', 'inspires', 'problem', {}),
           ('technique', 'inspires', 'technique2', {}), ('finding', 'reveals', 'technique', {}), ('technique', 'reveals', 'problem', {}),
           ('technique', 'cites', 'technique2', {}), ('missing', 'solves', 'problem', {})]

def test_relations_follow_the_type_table_and_outperforms_needs_a_condition_and_a_problem(client):
    g = Graph(client)
    named = {'direction': 'Post-training', 'direction2': 'Policy optimization', 'problem': 'Entropy collapse', 'technique': 'GRPO', 'technique2': 'DAPO',
             'finding': 'Entropy falls early'}
    ids = {key: g.node(key.rstrip('2'), name, **({'condition': 'GRPO runs'} if key == 'finding' else {})) for key, name in named.items()} | {'missing': MISSING}
    made = {}
    for source, kind, target, extra in ALLOWED:
        fields = {k: ids.get(v, v) if k == 'problem' else v for k, v in extra.items()}
        made[kind, source] = g.relate(ids[source], kind, ids[target], **fields)
    before = state(g)
    for source, kind, target, extra in REFUSED:
        fields = {k: ids.get(v, v) if k == 'problem' else v for k, v in extra.items()}
        assert 'paper or a quote' not in g.refused('relation', source=ids[source], type=kind, target=ids[target], evidence=g.source(), **fields)  # P20b
    assert state(g) == before
    page = g.read(node=ids['technique'])
    out, inc = {(r['type'], r['target']['id']) for r in items(page['outgoing'])}, {(r['type'], r['source']['id']) for r in items(page['incoming'])}
    assert out == {('belongs_to', ids['direction']), ('solves', ids['problem']), ('uses', ids['technique2'])}, out
    assert inc == {('based_on', ids['technique2']), ('outperforms', ids['technique2']), ('inspires', ids['finding'])}, inc
    better = next(r for r in items(page['incoming']) if r['type'] == 'outperforms')
    assert (better['id'], better['condition'], better['problem']['id'], better['source_status']) == (
        made['outperforms', 'technique2'], 'AIME 2024, Qwen2.5-32B', ids['problem'], 'paper'), better  # P20b: it cites the fixture source
    assert (better['created_by'], better['updated_by']) == ('codex', 'codex') and better['evidence']['paper']['id'] == g.cited and better['evidence']['quote'] is None, better

def test_cycles_are_refused_and_a_repeated_relation_returns_exists_without_a_log_record(client):
    g = Graph(client)
    a, b, c = (g.node('direction', name) for name in ('Post-training', 'Policy optimization', 'Clipping'))
    x, y, z = (g.node('technique', name) for name in ('REINFORCE', 'Proximal Policy Optimization', 'Group Relative Policy Optimization'))
    p1, p2 = g.node('problem', 'Entropy collapse'), g.node('problem', 'Length bias')
    first = [g.relate(b, 'belongs_to', a), g.relate(c, 'belongs_to', b), g.relate(y, 'based_on', x), g.relate(z, 'based_on', y)]
    before = state(g)
    for source, kind, target in ((a, 'belongs_to', c), (b, 'belongs_to', c), (a, 'belongs_to', a), (x, 'based_on', z), (y, 'based_on', z),
                                 (x, 'based_on', x)):
        assert 'paper or a quote' not in g.refused('relation', source=source, type=kind, target=target, evidence=g.source())  # P20b
    assert state(g) == before
    again = g.write('relation', source=z, type='based_on', target=y)
    assert again['status'] == 'exists' and again['relation']['id'] == first[3], again
    diamond = [g.relate(z, 'based_on', x), g.relate(x, 'uses', z), g.relate(z, 'uses', x)]  # based_on may branch; uses has no cycle rule
    better = [g.relate(z, 'outperforms', y, condition='AIME 2024', problem=p1), g.relate(z, 'outperforms', y, condition='AIME 2024', problem=p2)]
    same = g.write('relation', source=z, type='outperforms', target=y, condition='MATH-500', problem=p1)
    assert same['status'] == 'exists' and same['relation']['id'] == better[0], same
    created = [r['item'] for r in g.everything() if r['kind'] == 'relation']
    assert created == [*reversed(better), *reversed(diamond), *reversed(first)] and len(set(created)) == 9

def test_near_names_return_up_to_five_candidates_and_allow_similar_creates(client):
    g = Graph(client)
    t = g.node('technique', 'Decoupled Clip and Dynamic Sampling Policy Optimization', aliases=['DAPO'])
    p = g.node('problem', '熵坍缩', aliases=['Entropy collapse'])
    count = len(g.everything())
    for fields, expected in (({'type': 'technique', 'name': 'dapo'}, t), ({'type': 'problem', 'name': '  DAPO '}, t),
                             ({'type': 'technique', 'name': 'Decoupled Clip and Dynamic Sampling Policy Optimizations'}, t),
                             ({'type': 'technique', 'name': 'Entropy regulariser', 'aliases': ['entropy  COLLAPSE']}, p),
                             ({'type': 'problem', 'name': '熵坍缩'}, p)):
        value = g.write('node', **fields, **({'evidence': g.source()} if fields['type'] == 'problem' else {}))  # P20b: a problem needs a source
        assert value['status'] == 'similar' and 'node' not in value and 1 <= len(value['similar']) <= 5, (fields, value)
        assert all({'id', 'type', 'name', 'aliases', 'reason'} <= set(s) <= {'id', 'type', 'name', 'aliases', 'reason', 'source'} and s['reason']
                   for s in value['similar']), value  # adapted: a problem's candidate is its NodeHead, so it carries `source`
        assert expected in [s['id'] for s in value['similar']], (fields, value)
    assert len(g.everything()) == count and g.read()['counts']['technique'] == 2  # P20c: and the fixture holder
    unlike = [g.node('problem', '熵坍塌'), g.node('technique', 'Dynamic Sampling'), g.node('technique', 'Clip-Higher')]  # non-ASCII names: exact only
    forced = g.write('node', type='technique', name='Decoupled Clip and Dynamic Sampling Policy Optimizations', allow_similar=True)
    assert forced['status'] == 'created' and t in [s['id'] for s in forced['similar']], forced
    for n in range(6):
        g.write('node', type='technique', name=f'Shared alias holder {"ABCDEF"[n]}', aliases=['PO'], allow_similar=True)
    crowd = g.write('node', type='technique', name='po')
    assert crowd['status'] == 'similar' and len(crowd['similar']) == 5, crowd
    assert len(g.everything()) == count + len(unlike) + 7 and len(items(g.read(search='Shared alias holder')['nodes'])) == 6

"""§6 derived reads over the real /mcp route and HTTP: training-data lineage up and down (depth 2 by default, at most 4), overlaps and
adoption both ways, the comparison on an evaluation's page (by metric, highest first, lowest first when any result in the group has
lower_is_better; at most 50 rows per group for Agents with `more`, every row for the UI) and a technique's spawned directions (directions of
its based_on followups it does not belong to, with counts, depth as for foundations). In-process app, self-made Library in tmp_path."""
from __future__ import annotations

from .conftest import GRAPH, LENGTHS, SWEEP, groups, ident, ids_in, ok, spawned, strings

def test_lineage_comparison_and_spawned_directions(g, client):
    t, u = g.node('technique', 'DAPO'), g.node('technique', 'GRPO')
    chain = []
    for name in ('Common Crawl', 'OpenWebMath', 'NuminaMath', 'Big-Math', 'DAPO-Math-17K'):  # each derived from the one before
        chain.insert(0, g.record('training_data', 'dataset', name, t, 'pretraining', allow_similar=True, derived_from=chain[:1]))
    a, b, c, d, e = chain
    aime = g.record('evaluation', 'benchmark', 'AIME 2024', t, 'evaluated_on')
    suite = g.record('evaluation', 'suite', 'Math suite', t, 'evaluated_on', adopts=[aime])
    assert g.write('record', id=a, overlaps=[aime])['status'] == 'updated'
    assert (ids_in(g.read(record=a)['upstream']), ids_in(g.read(record=a, depth=4)['upstream']), ids_in(g.read(record=e)['downstream'])) == ({b, c}, {b, c, d, e}, {d, c})
    assert (ids_in(g.read(record=a)['record']['overlaps']), ids_in(g.read(record=aime)['overlapped_by'])) == ({aime}, {a})  # adapted: `record` lists, `overlapped_by`
    assert (ids_in(g.read(record=aime)['adopted_by']), ids_in(g.read(record=suite)['record']['adopts'])) == ({suite}, {aime})  # adapted: lists in `record`
    for n in range(55):
        g.result(t, aime, 'avg@32', n + 1.5, evidence=SWEEP, setting={'seeds': n + 1})
    g.result(u, aime, 'length', 2100, evidence=LENGTHS, unit='tokens', lower_is_better=True)
    g.result(t, aime, 'length', 1250, evidence=LENGTHS, unit='tokens', setting={'model': 'Qwen2.5-32B'})
    agent, ui = groups(g.read(record=aime)), groups(ok(client.get(f'{GRAPH}/records/{aime}')))
    assert [row['value'] for row in agent['avg@32']['results']] == [55.5 - n for n in range(50)] and agent['avg@32']['more'] == 5, agent['avg@32']  # adapted: `results`
    assert [row['value'] for row in ui['avg@32']['results']] == [55.5 - n for n in range(55)]  # adapted: `results`
    first = agent['length']['results'][0]  # adapted: `results`
    assert [(ident(row['technique']), row['value']) for row in agent['length']['results']] == [(t, 1250), (u, 2100)]  # adapted: `results`
    assert (first['unit'], first['setting']['model']) == ('tokens', 'Qwen2.5-32B') and LENGTHS['quote'] in strings(first), first
    po, mr, ag, ca = (g.node('direction', name) for name in ('Policy optimization', 'Math reasoning', 'Agentic RL', 'Code agents'))
    r1, x, y = (g.node('technique', name) for name in ('DeepSeek-R1 recipe', 'Agent RL recipe', 'Code agent recipe'))
    for source, kind, target in ((u, 'belongs_to', po), (t, 'belongs_to', po), (t, 'belongs_to', mr), (r1, 'belongs_to', mr), (x, 'belongs_to', ag),
                                 (y, 'belongs_to', ca), (t, 'based_on', u), (r1, 'based_on', u), (x, 'based_on', t), (y, 'based_on', x)):
        g.relate(source, kind, target)
    assert (spawned(g.read(node=u)), spawned(g.read(node=u, depth=3)), spawned(g.read(node=y))) == ({mr: 2, ag: 1}, {mr: 2, ag: 1, ca: 1}, {})

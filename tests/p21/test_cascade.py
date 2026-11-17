"""§5 over the real /mcp route and HTTP: a paper used only by a record attachment or a result source outlives the node it was attached to
and a restart; deleting a node takes its record attachments and results, then the records nobody uses, then the records only their lists
used, then the papers, in one log record; deleting a record takes its attachments, results and list entries; deleting a paper takes the
attachments it alone sourced and leaves results their quote. Hidden sources hide attachments, results and records from Agents (counts,
pages, comparison, search, log); an Agent's delete that would take one is refused, the user's goes. In-process app, Library in tmp_path."""
from __future__ import annotations

import json

from .conftest import AIME, FOLDERS, PRIVATE, ROW, G, GRAPH, files, attached, groups, hide, http_log, ids, ids_in, ok, opened, ranking, recs, results, strings, where

def test_papers_used_by_records_or_results_stay_and_deletes_take_what_nobody_uses_layer_by_layer(data_dir, lib):
    files(lib)
    with opened(data_dir) as active:
        ok(active.post(FOLDERS, json={'path': str(lib / 'Wiki'), 'name': 'Wiki'}), 201)
        g = G(active)
        t, u, x, y = (g.node('technique', name) for name in ('DAPO', 'GRPO', 'Holder', 'Builder'))
        p1 = g.made('paper', title='DAPO-Math-17K card', locations=[where('Wiki', 'papers/table.pdf')], node=x, role='proposes')
        p2 = g.made('paper', title='DAPO', locations=[where('Wiki', 'papers/dapo.pdf')], node=x, role='applies')
        raw = g.record('training_data', 'dataset', 'Raw math pool', y, 'builds', evidence={'paper': p1})
        mix = g.record('training_data', 'dataset', 'DAPO-Math-17K', t, 'rl', evidence={'paper': p1}, derived_from=[raw])
        aime = g.record('evaluation', 'benchmark', 'AIME 2024', t, 'evaluated_on')
        on_u = g.made('attach', record=aime, node=u, role='evaluated_on', evidence=AIME)
        r1, r2 = g.result(t, aime, 'avg@32', 50.0, evidence={'paper': p2, **AIME}), g.result(u, aime, 'avg@32', 30.0)
        assert g.write('delete', kind='node', id=x)['status'] == 'deleted'
    with opened(data_dir) as active:  # a restart: its clean-up keeps them too
        g = G(active)
        assert [g.read(paper=p)['paper']['id'] for p in (p1, p2)] == [p1, p2]
        assert g.write('delete', kind='node', id=y)['status'] == 'deleted' and g.read(record=raw)['record']['id'] == raw  # still in mix's list
        assert g.write('delete', kind='node', id=t)['status'] == 'deleted'
        gone = {x['id'] for x in g.everything()[0]['cascade']}  # the rows themselves (a gone result still names its evaluation)
        assert {mix, raw, p1, p2, r1} <= gone and not {aime, on_u, r2, u} & gone, gone
        for key, item in (('record', mix), ('record', raw), ('paper', p1), ('paper', p2)):
            assert 'not found' in g.missing(**{key: item})
        assert ranking(g.read(record=aime)) == {'avg@32': [(u, 30.0)]} and attached(g.read(record=aime)) == [(u, 'evaluated_on')]
        e2 = g.record('evaluation', 'benchmark', 'MATH-500', u, 'evaluated_on')
        suite = g.record('evaluation', 'suite', 'Math suite', u, 'evaluated_on', adopts=[aime, e2])
        data = g.record('training_data', 'dataset', 'Contaminated set', u, 'sft', overlaps=[aime])
        assert g.write('delete', kind='record', id=aime)['status'] == 'deleted'
        record = g.everything()[0]
        assert (record['op'], record['kind'], record['item']) == ('delete', 'record', aime) and {on_u, r2} <= strings(record['cascade']), record
        assert (ids_in(g.read(record=suite)['record']['adopts']), ids_in(g.read(record=data)['record']['overlaps']), results(g.read(node=u))) == ({e2}, set(), {})  # adapted: lists in `record`
        p3 = g.made('paper', title='Contamination report', locations=[where('Wiki', 'papers/table.pdf')], node=u, role='applies')
        by_paper = g.made('attach', record=data, node=u, role='rl', evidence={'paper': p3})
        r3 = g.result(u, e2, 'pass@1', 32.5, evidence={'paper': p3, **ROW})
        assert g.write('delete', kind='paper', id=p3)['status'] == 'deleted'
        assert by_paper in strings(g.everything()[0]['cascade']) and [(i, r) for i, r, _ in recs(g.read(node=u)) if i == data] == [(data, 'sft')]
        assert ROW['quote'] in strings(results(g.read(node=u))[r3]) and p3 not in strings(results(g.read(node=u))[r3])

def test_hidden_sources_hide_attachments_results_and_records_from_agents_and_agents_cannot_delete_them(g, client, folders):
    t, u = g.node('technique', 'DAPO'), g.node('technique', 'GRPO')
    aime = g.record('evaluation', 'benchmark', 'AIME 2024', u, 'evaluated_on')
    hidden_on = g.made('attach', record=aime, node=t, role='evaluated_on', evidence=PRIVATE)
    secret = g.record('training_data', 'dataset', 'Private mix', t, 'sft', evidence=PRIVATE)
    shown, unseen = g.result(u, aime, 'avg@32', 30.0), g.result(t, aime, 'avg@32', 47.5, evidence=PRIVATE)
    hide(client, folders['Wiki'], 'private')
    seen = [g.read(), g.read(node=t), g.read(node=u), g.read(record=aime), g.read(search='private mix'), g.read(search='aime'), g.everything()]
    assert {k: seen[0]['counts'][k] for k in ('training_data', 'evaluation', 'result')} == {'training_data': 0, 'evaluation': 1, 'result': 1}, seen[0]
    assert (recs(seen[1]), results(seen[1]), recs(seen[2]), list(results(seen[2]))) == ([], {}, [(aime, 'evaluated_on', 'benchmark')], [shown])
    assert (attached(seen[3]), ranking(seen[3])) == ([(u, 'evaluated_on')], {'avg@32': [(u, 30.0)]})
    assert (ids(seen[4].get('records', [])), ids(seen[5].get('records', []))) == ([], [aime]) and 'not found' in g.missing(record=secret)
    assert not {secret, hidden_on, unseen} & strings(seen) and 'private/' not in json.dumps(seen) and 'hidden' not in json.dumps(seen)
    assert {k: ok(client.get(GRAPH))['counts'][k] for k in ('training_data', 'evaluation', 'result')} == {'training_data': 1, 'evaluation': 1, 'result': 2}
    ui = {key: ok(client.get(f'{GRAPH}/{key}')) for key in (f'records/{aime}', f'nodes/{t}')}
    rows = [row for group in groups(ui[f'records/{aime}']).values() for row in group['results']]  # adapted: `comparison` groups, rows in `results`
    assert {row['id']: row.get('hidden', False) for row in rows} == {shown: False, unseen: True}, rows
    assert {x['record']['id']: x.get('hidden', False) for x in ui[f'nodes/{t}']['records']['items']} == {aime: True, secret: True}
    count = len(http_log(client))
    for kind, item in (('node', t), ('record', aime)):
        assert 'only the user can delete this' in g.refused('delete', kind=kind, id=item)
    assert len(http_log(client)) == count and client.delete(f'{GRAPH}/nodes/{t}').status_code == 204
    assert {secret, unseen, hidden_on} <= strings(http_log(client)[0]['cascade'])
    assert 'private mix' not in json.dumps(g.read(log=True)).lower()  # supervisor (review 2): a dropped hidden record's entries stay hidden

def test_a_record_whose_attachments_are_all_hidden_is_hidden_from_agents_though_a_visible_record_lists_it(g, client, folders):  # §5
    t = g.node('technique', 'DAPO')
    raw = g.record('training_data', 'dataset', 'Private pool', t, 'builds', evidence=PRIVATE)
    mix = g.record('training_data', 'dataset', 'DAPO-Math-17K', t, 'rl', derived_from=[raw])
    hide(client, folders['Wiki'], 'private')
    seen = [g.read(), g.read(record=mix), g.read(node=t), g.read(search='pool')]
    assert 'not found' in g.missing(record=raw) and seen[0]['counts']['training_data'] == 1 and raw not in strings(seen), seen
    g.write('record', id=mix, derived_from=[])  # supervisor (pre-pass): an Agent's list update keeps the reference it cannot see
    assert ok(client.get(f'{GRAPH}/records/{mix}'))['record']['derived_from'][0]['id'] == raw

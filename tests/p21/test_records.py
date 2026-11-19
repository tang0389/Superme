"""§2 records and §3 attaching over the real /mcp route: a record has a type-bound kind and is made on a node with a role and evidence;
near names of the same type answer similar; derived_from / overlaps / adopts take ids of the right type, never a cycle, and replace the
whole list; a role must fit both the record type and the node type, needs a paper or a verbatim quote, repeats answer exists, stages live
side by side. In-process app, self-made Library in tmp_path."""
from __future__ import annotations

from .conftest import AIME, QUOTE_REFUSED, Q, ids, ids_in, recs, strings, where

def test_a_record_needs_its_kind_a_node_a_role_and_evidence_and_keeps_its_lists_typed_and_acyclic(g):
    t, d = g.node('technique', 'DAPO'), g.node('direction', 'Policy optimization')
    new = dict(type='training_data', kind='dataset', name='DAPO-Math-17K', node=t, role='rl', evidence=AIME)
    before = (g.read(), g.everything())
    for change in ({'kind': None}, {'kind': 'benchmark'}, {'type': 'evaluation', 'role': 'evaluated_on'}, {'type': 'model'}, {'node': None},
                   {'role': None}, {'evidence': None}, {'name': ''}, {'name': 'x' * 121}, {'aliases': [f'a{n}' for n in range(11)]}, {'description': 'x' * 1001}):
        g.refused('record', **{k: v for k, v in {**new, **change}.items() if v is not None})
    assert (g.read(), g.everything()) == before
    mix = g.made('record', **new)
    assert recs(g.read(node=t)) == [(mix, 'rl', 'dataset')]
    near = g.write('record', **{**new, 'name': 'DAPO Math 17K'})
    assert near['status'] == 'similar' and mix in ids(near['similar']), near
    g.made('record', **{**new, 'name': 'DAPO Math 17K', 'allow_similar': True})
    aime = g.record('evaluation', 'benchmark', 'AIME 2024', t, 'evaluated_on')
    g.record('evaluation', 'metric', 'DAPO-Math-17K', t, 'evaluated_on')  # same name, other type: not similar
    loop = g.record('training_data', 'feedback_loop', 'Verifier loop', t, 'builds')
    suite = g.record('evaluation', 'suite', 'Math suite', d, 'measures', adopts=[aime])
    assert g.write('record', id=mix, derived_from=[loop], overlaps=[aime])['status'] == 'updated'
    page = g.read(record=mix)
    assert (ids_in(page['upstream']), ids_in(page['record']['overlaps'])) == ({loop}, {aime}), page  # adapted: the lists sit in `record`
    before = (g.read(record=mix), g.read(record=suite), g.everything())
    for fields in ({'id': mix, 'derived_from': [aime]}, {'id': mix, 'overlaps': [loop]}, {'id': suite, 'adopts': [loop]}, {'id': loop, 'derived_from': [mix]},
                   {'id': mix, 'derived_from': [mix]}, {'id': aime, 'adopts': [suite]}, {'id': mix, 'derived_from': ['00000000-0000-4000-8000-000000000000']},
                   {'id': mix, 'type': 'evaluation'}):
        g.refused('record', **fields)
    assert (g.read(record=mix), g.read(record=suite), g.everything()) == before
    assert g.write('record', id=mix, derived_from=[])['status'] == 'updated'  # the list is replaced as a whole; the others stay
    page = g.read(record=mix)
    assert (ids_in(page['upstream']), ids_in(page['record']['overlaps']), page['record']['kind']) == (set(), {aime}, 'dataset'), page  # adapted: lists in `record`
    assert g.write('record', id=mix, node=t, role='sft', evidence=AIME)['status'] == 'updated'
    assert {(mix, 'rl', 'dataset'), (mix, 'sft', 'dataset'), (loop, 'builds', 'feedback_loop')} <= set(recs(g.read(node=t)))

def test_attaching_fits_the_role_to_both_types_needs_a_source_and_keeps_stages_apart(g):
    t, u, v = (g.node('technique', name) for name in ('DAPO', 'GRPO', 'PPO'))
    d, pr = g.node('direction', 'Policy optimization'), g.node('problem', 'Entropy collapse', evidence=AIME)
    p = g.made('paper', title='DAPO', locations=[where('Wiki', 'papers/dapo.pdf')], node=t, role='proposes')
    mix, aime = g.record('training_data', 'dataset', 'DAPO-Math-17K', t, 'rl'), g.record('evaluation', 'benchmark', 'AIME 2024', t, 'evaluated_on')
    count = len(g.everything())
    for record, node, role in ((mix, d, 'rl'), (mix, u, 'evaluated_on'), (mix, u, 'measures'), (aime, u, 'measures'), (aime, d, 'evaluated_on'),
                               (aime, u, 'sft'), (mix, pr, 'builds'), (aime, pr, 'evaluated_on'), (mix, u, 'proposes'), (mix, u, 'finetuning')):
        g.refused('attach', record=record, node=node, role=role, evidence=AIME)
    g.refused('attach', record=mix, node=v, role='sft')
    assert QUOTE_REFUSED in g.refused('attach', record=mix, node=v, role='sft', evidence=Q('AIME', 'On AIME 2024 DAPO reaches 60.0 avg@32'))
    assert len(g.everything()) == count
    stages = ('pretraining', 'continued_pretraining', 'sft', 'preference', 'rl', 'validation', 'builds')
    made = [g.made('attach', record=mix, node=u, role=role, evidence=AIME) for role in stages]
    made += [g.made('attach', record=aime, node=u, role='evaluated_on', evidence=AIME), g.made('attach', record=aime, node=d, role='measures', evidence=AIME)]
    by_paper = g.made('attach', record=mix, node=v, role='sft', evidence={'paper': p})
    assert g.write('attach', record=mix, node=u, role='sft', evidence=AIME)['status'] == 'exists'
    assert recs(g.read(node=u)) == sorted([(mix, role, 'dataset') for role in stages] + [(aime, 'evaluated_on', 'benchmark')])
    assert recs(g.read(node=d)) == [(aime, 'measures', 'benchmark')] and p in strings(g.read(node=v)['records'])
    log = g.everything()
    assert len(log) == count + 10 and [(x['op'], x['kind'], x['item']) for x in log[:10]] == [('create', 'attachment', i) for i in [*made, by_paper][::-1]], log[:10]

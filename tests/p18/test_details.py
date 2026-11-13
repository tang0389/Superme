"""Contract §3 (details: three kinds, limits, normalisation, update replaces the list, history, content hash, pins) and §4 (detail filters
on both lanes, header details, superseded and disabled entries). Protocol simulation over the real /mcp route and the HTTP entries API;
packaging's version rules run for real inside the app (real library execution)."""
from __future__ import annotations

import json

from .conftest import (BODY, MEMORY, PARAPHRASE, PINNED, QDRANT, Agent, create, error, get, heads, identifier, ids, listed, number, ok, patch,
                       refused, semantic_on, settle, shape, version)

GOOD = [version(' PyTorch ', 'v2.1', condition='CUDA 12 wheels'), version('pytorch', '2.1', condition='CUDA 12 wheels'),  # one item after §3
        version('vllm', '1.0.0-rc.1'), version('vllm', '1.0.0+build.5'), version('model', 'gpt-4o-2024-08-06'),
        number('Batch Size', 32, 'samples'), number('batch size', 32.0, 'samples'), number('lr', 0.0003),
        identifier('  arXiv:2401.00001 '), identifier('arXiv:2401.00001'), identifier('ARXIV:2401.00001'),
        identifier('一' * 200), version('库' * 80, '1', condition='c' * 200), number('步' * 80, -1.5, 'u' * 16)]
STORED = [('version', 'pytorch', '2.1', None, 'CUDA 12 wheels'), ('version', 'vllm', '1.0.0rc1', None, None), ('version', 'vllm', '1.0.0+build.5', None, None),
          ('version', 'model', 'gpt-4o-2024-08-06', None, None), ('number', 'batch size', 32, 'samples', None), ('number', 'lr', 0.0003, None, None),
          ('identifier', '', 'arXiv:2401.00001', None, None), ('identifier', '', 'ARXIV:2401.00001', None, None), ('identifier', '', '一' * 200, None, None),
          ('version', '库' * 80, '1', None, 'c' * 200), ('number', '步' * 80, -1.5, 'u' * 16, None)]
BAD = [[version('torch', '2.1', extra='x')], [{'kind': 'version', 'subject': 'torch'}], [{'kind': 'date', 'value': '2026'}], [version('', '2.1')],
       [version('a' * 81, '2.1')], [version('torch', 'x' * 65)], [version('torch', '')], [number('lr', '0.1')], [number('lr', True)],
       [number('lr', 1, 'u' * 17)], [number('n' * 81, 1)], [number('', 1)], [identifier('')], [identifier('i' * 201)],
       [identifier('x', condition='c' * 201)], [identifier(f'id-{n}') for n in range(21)], identifier('not-a-list')]

def test_details_are_checked_normalised_and_deduplicated_over_mcp_and_http(start):
    with start() as active:
        agent = Agent(active)
        made = agent.do('memory_remember', title='Details normalise on remember', approach=f'Submit typed details. {BODY}', scope='p18', details=GOOD)
        assert made['status'] == 'created', made
        full = agent.do('memory_recall', id=made['entry']['id'])
        assert shape(full['details']) == STORED and get(active, full)['details'] == full['details']  # submission order, duplicates dropped
        assert len(ok(active.get(MEMORY))['items'][0]['details']) == len(STORED)  # list DTO carries details too
        for bad in BAD:
            text = refused(agent, 'memory_remember', title='Rejected details note', approach=f'Bad details. {BODY}', scope='p18', details=bad)
            assert all(kind in text for kind in ('version', 'number', 'identifier')), (bad, text)  # the fixed text lists the three kinds
            error(active.post(MEMORY, json={'title': 'Rejected details note', 'approach': 'x', 'scope': 'p18', 'details': bad}), 422, 'validation_error')
        for raw in ('NaN', 'Infinity', '-Infinity', '1e999'):
            body = '{"title": "Rejected details note", "approach": "x", "scope": "p18", "details": [{"kind": "number", "name": "lr", "value": %s}]}' % raw
            error(active.post(MEMORY, content=body, headers={'content-type': 'application/json'}), 422, 'validation_error')
        twenty = create(active, 'Twenty details are allowed', [identifier(f'id-{n}') for n in range(20)])
        assert [item['value'] for item in twenty['details']] == [f'id-{n}' for n in range(20)]
        assert listed(active) == [twenty['id'], made['entry']['id']]  # nothing else was written

def test_update_replaces_the_list_keeps_history_ignores_details_in_the_hash_and_respects_pins(start):
    with start() as active:
        agent = Agent(active, 'codex')
        fields = {'title': 'Match the CUDA toolkit to flash-attn wheels', 'approach': f'Build with the toolkit the wheel names. {BODY}', 'scope': 'cuda'}
        made = agent.do('memory_remember', **fields, details=[version('cuda', '12.1'), identifier('flash-attn')])
        key = made['entry']['id']
        again = agent.do('memory_remember', **fields, details=[version('cuda', '12.4')])
        assert (again['status'], again['entry']['id']) == ('exists', key)  # the content hash leaves details out
        first = [('version', 'cuda', '12.1', None, None), ('identifier', '', 'flash-attn', None, None)]
        assert agent.do('memory_update', id=key, version=1, verified=True)['entry']['version'] == 2
        assert shape(get(active, key)['details']) == first  # no details argument: unchanged
        only = agent.do('memory_update', id=key, version=2, details=[number('build minutes', 42, 'min')])
        assert only['status'] == 'updated' and only['entry']['version'] == 3  # a details-only change is a new version
        assert shape(agent.do('memory_recall', id=key)['details']) == [('number', 'build minutes', 42, 'min', None)]
        assert agent.do('memory_update', id=key, details=[])['entry']['version'] == 4
        current = get(active, key)
        assert current['details'] == [] and current['title'] == fields['title'] and current['updated_by'] == 'codex'
        past = ok(active.get(f'{MEMORY}/{key}/history'))['items']
        assert [(item['version'], shape(item['entry']['details'])) for item in past] == [
            (3, [('number', 'build minutes', 42, 'min', None)]), (2, first), (1, first)]
        refused(agent, 'memory_update', id=key, details=[identifier('')])
        user = patch(active, current, details=[identifier('sm_90')])  # HTTP PATCH, same rules
        error(active.patch(f'{MEMORY}/{key}', json={'expected_version': user['version'], 'details': [number('lr', 'fast')]}), 422, 'validation_error')
        pinned = patch(active, user, pinned=True)
        assert PINNED in refused(agent, 'memory_update', id=key, details=[identifier('agent-change')])
        assert get(active, key)['details'] == pinned['details'] == user['details'] and get(active, key)['version'] == pinned['version']
        assert shape(patch(active, pinned, details=[identifier('sm_80')])['details']) == [('identifier', '', 'sm_80', None, None)]  # the user is not bound

def test_detail_filters_compare_versions_numbers_and_identifiers(start):
    with start() as active:
        agent = Agent(active)
        one = create(active, 'Torch compiles flash kernels', [version('torch', '2.1'), number('lr', 0.001), identifier('arXiv:2401.00001')])['id']
        two = create(active, 'Torch changes the default allocator', [version('Torch', 'v2.3.0'), number('batch_size', 64, 'samples')])['id']
        three = create(active, 'Nightly torch build breaks pickling', [version('torch', 'nightly-2024'), identifier('arXiv:2402.12345')])['id']
        four = create(active, 'Release candidate torch wheels', [version('ｔｏｒｃｈ', '1.0.0-rc.1')])['id']
        create(active, 'Torch note without details')
        old = create(active, 'Old torch pin', [version('torch', '1.13')])
        old = patch(active, old, superseded=True, superseded_reason='Newer pin', superseded_by=one)['id']
        patch(active, create(active, 'Disabled torch note', [version('torch', '2.2'), identifier('arXiv:2401.99999')]), suppressed=True)
        torch = lambda **query: {'kind': 'version', 'subject': ' TORCH ', **query}
        cases = [(torch(), False, [four, three, two, one]), (torch(), True, [old, four, three, two, one]),  # no query: newest first
                 (torch(op='>=', version='2.1'), True, [two, one]), (torch(op='=', version='2.1.0'), False, [one]),
                 (torch(op='<', version='1.0.0'), False, [four]), (torch(op='<=', version='1.13.0'), True, [old, four]),
                 (torch(version='NIGHTLY-2024'), False, [three]), (torch(op='>', version='2.3'), True, []),
                 ({'kind': 'number', 'name': 'LR', 'op': '<', 'value': 0.01}, False, [one]), ({'kind': 'number', 'name': 'batch_size', 'value': 64}, False, [two]),
                 ({'kind': 'number', 'name': ' Batch_Size', 'op': '>', 'value': 64}, False, []), ({'kind': 'number', 'name': 'batch_size'}, False, [two]),
                 ({'kind': 'identifier', 'value': 'arXiv:24', 'prefix': True}, True, [three, one]), ({'kind': 'identifier', 'value': 'arXiv:2401.00001'}, False, [one]),
                 ({'kind': 'identifier', 'value': 'arxiv:2401.00001'}, False, []), ({'kind': 'identifier', 'value': 'arXiv:24'}, False, [])]
        for detail, superseded, expected in cases:
            assert ids(agent, detail=detail, include_superseded=superseded, limit=20) == expected, detail
        found = {head['id']: head['details'] for head in heads(agent, detail=torch(op='>=', version='2.1'))}
        assert {key: shape(value) for key, value in found.items()} == {one: [('version', 'torch', '2.1', None, None)],
                                                                        two: [('version', 'torch', '2.3.0', None, None)]}  # only the matching items
        [head] = heads(agent, detail={'kind': 'number', 'name': 'batch_size', 'op': '>=', 'value': 64})
        assert shape(head['details']) == [('number', 'batch_size', 64, 'samples', None)]
        [head] = heads(agent, detail={'kind': 'identifier', 'value': 'arXiv:2401', 'prefix': True})
        assert shape(head['details']) == [('identifier', '', 'arXiv:2401.00001', None, None)]
        for bad in (torch(op='>', version='nightly-2024'), torch(op='~=', version='2.1'), {'kind': 'version', 'version': '2.1'},
                    {'kind': 'number', 'value': 1}, {'kind': 'number', 'name': 'lr', 'value': 'x'}, {'kind': 'identifier', 'prefix': True},
                    {'kind': 'date', 'value': '2026'}):
            refused(agent, 'memory_recall', detail=bad)

def test_details_filter_both_lanes_without_reordering_and_a_details_only_change_is_not_reembedded(start, fake):
    with start() as active:
        agent = Agent(active)
        loud = create(active, 'grebe grebe grebe tuning sweep', [identifier('run-1')])['id']
        mid = create(active, 'grebe tuning notes', [identifier('other-2')])['id']
        quiet = create(active, 'tuning once with a grebe', [identifier('run-3')])['id']
        target = create(active, QDRANT['title'], [version('qdrant-client', '1.12.0')], approach=QDRANT['approach'], outcome=QDRANT['outcome'], scope='qdrant')
        semantic_on(active)
        plain = ids(agent, query='grebe', limit=20)
        assert set(plain) >= {loud, mid, quiet}
        assert ids(agent, query='grebe', limit=20, detail={'kind': 'identifier', 'value': 'run-', 'prefix': True}) == [key for key in plain if key in (loud, quiet)]
        assert {head['id']: head['matched'] for head in heads(agent, query=PARAPHRASE)}.get(target['id']) == ['semantic']  # meaning only, no shared word
        newer = heads(agent, query=PARAPHRASE, detail={'kind': 'version', 'subject': 'qdrant-client', 'op': '>=', 'version': '1.12'})
        assert [(head['id'], head['matched']) for head in newer] == [(target['id'], ['semantic'])]
        assert heads(agent, query=PARAPHRASE, detail={'kind': 'version', 'subject': 'qdrant-client', 'op': '<', 'version': '1.12'}) == []
        embedded = lambda since: json.dumps(fake.bodies('/embeddings', since), ensure_ascii=False)
        seen = len(fake.requests)
        changed = agent.do('memory_update', id=target['id'], details=[version('qdrant-client', '1.13.0')])['entry']
        settle(active)
        assert changed['version'] == target['version'] + 1 and QDRANT['title'] not in embedded(seen)  # no vector made again
        assert ids(agent, query=PARAPHRASE, detail={'kind': 'version', 'subject': 'qdrant-client', 'op': '>', 'version': '1.12.0'}) == [target['id']]
        agent.do('memory_update', id=target['id'], title='QdrantClient path mode holds one file lock')
        settle(active)
        assert 'holds one file lock' in embedded(seen)  # a content change is embedded again (the counter works)

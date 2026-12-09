"""Contract §2 on graphs written through library_graph_write: GET /graph/map layers (the centre first, directions then names within a
layer; v0.30.1: a centre is required, no whole-graph map), depth 1-4, 100 nodes and `more`, relations with both ends kept, no papers, `hidden: true`, 404 / 422, the
token; belongs_to needs no source (P20b: the unsourced list is gone, other relations need one); the MCP tools stay as in P19 but unsourced."""
from __future__ import annotations

from p19.test_derived import EDGES, NODES, build
from p19.test_hidden import CLIP, PRIVATE

from .conftest import BASE, GRAPH, Graph, error, hide, inside, items, ok, quoted, where

MAP = f'{GRAPH}/map'
L1, L2, L3 = ['po', 'entropy', 'grpo', 'length'], ['clip', 'root', 'clipcov', 'r1', 'drgrpo', 'ppo', 'finding'], ['asym', 'reinforce']  # directions first
BUILTIN = {'memory_remember', 'memory_recall', 'memory_update', 'memory_topic', 'library_browse', 'library_read', 'library_search', 'skill_list', 'skill_read',
           'library_graph_read', 'library_graph_write', 'library_wiki_read', 'library_wiki_write'}

def seen(client, n, **params):
    """-> (node keys in order, {(source, type, target)} by key, more); every relation keeps both ends among the nodes."""
    body = ok(client.get(MAP, params=params))
    assert set(body) == {'nodes', 'relations', 'more'} and all({'id', 'type', 'name'} <= set(x) for x in body['nodes']), body
    key = {v: k for k, v in n.items()}
    ids = [x['id'] for x in body['nodes']]
    for r in body['relations']:
        assert {'id', 'type', 'source', 'target'} <= set(r) <= {'id', 'type', 'source', 'target', 'hidden'} and {r['source'], r['target']} <= set(ids), r
    return [key.get(i, i) for i in ids], {(key[r['source']], r['type'], key[r['target']]) for r in body['relations']}, body['more']

def test_a_node_map_walks_relations_both_ways_layer_by_layer(client):
    n = build(Graph(client))
    for depth, layers in ((None, [L1, L2]), (1, [L1]), (4, [L1, L2, L3, ['upper']])):
        keys, relations, more = seen(client, n, node=n['dapo'], **({'depth': depth} if depth else {}))
        assert keys == ['dapo', *sum(layers, [])] and more == 0, (depth, keys)  # no paper, no unreachable 'agents'
        assert relations == {e for e in EDGES if {e[0], e[2]} <= set(keys)}, (depth, relations)
    error(client.get(MAP, params={'node': '00000000-0000-4000-8000-000000000000'}), 404, 'not_found')
    error(client.get(MAP), 422, 'validation_error')  # v0.30.1 (user 2026-11-18): no whole-graph map
    for depth in (0, 5):
        error(client.get(MAP, params={'node': n['dapo'], 'depth': depth}), 422, 'validation_error')

def test_the_map_keeps_100_nodes_nearest_layers_first_and_counts_the_rest(client):  # user 2026-11-15: 300 -> 100
    g = Graph(client)
    hub = g.node('direction', 'Hub', allow_similar=True)
    zones = [g.node('direction', f'Zone {i:03d}', allow_similar=True) for i in range(98)]
    for zone in zones:
        g.relate(zone, 'belongs_to', hub)
    methods = [g.node('technique', f'Method {c}', allow_similar=True) for c in 'EDCBA']  # first by name, one layer further out
    for i, method in enumerate(methods):
        g.relate(method, 'belongs_to', zones[i])
    body = ok(client.get(MAP, params={'node': hub}))
    assert [x['id'] for x in body['nodes']] == [hub, *zones, methods[-1]] and body['more'] == 4
    assert {(r['source'], r['type'], r['target']) for r in body['relations']} == {*((zone, 'belongs_to', hub) for zone in zones), (methods[-1], 'belongs_to', zones[4])}

def test_the_map_lists_items_hidden_from_agents_with_hidden_true(client, folders):
    g = Graph(client)
    d, a, b = g.node('direction', 'Policy optimization'), g.node('technique', 'DAPO'), g.node('technique', 'Clip-Cov')
    p_vis, p_hid = g.node('problem', 'Entropy collapse'), g.node('problem', 'Entropy drops early', evidence=PRIVATE)
    r_vis = g.relate(a, 'solves', p_vis, evidence=quoted('Wiki', 'rl/dapo.md', CLIP, anchor='Clip-Higher'))
    r_hid = g.relate(b, 'solves', p_vis, evidence=PRIVATE)
    for node in (a, b, p_vis, p_hid):
        g.relate(node, 'belongs_to', d)
    hide(client, folders['Wiki'], 'private')
    body = ok(client.get(MAP, params={'node': p_vis}))
    marks = {x['id']: x.get('hidden', False) for x in body['nodes'] + body['relations']}
    assert {k: marks[k] for k in (d, a, b, p_vis, p_hid, r_vis, r_hid)} == {d: False, a: False, b: False, p_vis: False, p_hid: True, r_vis: False, r_hid: True}, body
    assert [(x['id'], x.get('hidden')) for x in ok(client.get(MAP, params={'node': p_hid}))['nodes'][:1]] == [(p_hid, True)]

def test_belongs_to_needs_no_source_and_the_agent_tools_stay_the_same(client, folders, sandbox):  # P20b (user 2026-11-16): rewritten
    g = Graph(client)
    d, t, p = g.node('direction', 'Policy optimization'), g.node('technique', 'DAPO'), g.node('problem', 'Entropy collapse')
    pa = g.made('paper', title='DAPO: An Open-Source LLM RL System at Scale', locations=[where('Wiki', 'papers/dapo.pdf')])
    g.relate(t, 'belongs_to', d)
    cited = g.relate(p, 'belongs_to', d, evidence={'paper': pa})  # belongs_to may still carry a source
    assert 'paper or a quote' in g.refused('relation', source=t, type='solves', target=p)
    assert client.get(f'{GRAPH}/unsourced').status_code == 404 and 'unsourced' not in g.read() and 'unsourced' not in ok(client.get(GRAPH))
    assert {r['id']: r['source_status'] for r in items(g.read(node=d)['incoming'])}[cited] == 'paper'
    tools = g.agent.tools()
    assert set(tools) == BUILTIN and set(tools['library_graph_read']['inputSchema']['properties']) == {'search', 'node', 'paper', 'record', 'log', 'item', 'before', 'depth'}  # P21
    assert tools['library_graph_write']['inputSchema']['properties']['op']['enum'] == ['node', 'relation', 'paper', 'record', 'attach', 'result', 'delete']  # P21
    from fastapi.testclient import TestClient
    from superme.app import create_app
    from superme.core.credentials import MemoryKeyring
    with TestClient(create_app(data_dir=inside(sandbox / 'tokened'), keyring=MemoryKeyring(), enable_new_clients=True), base_url=BASE) as active:
        assert active.get(MAP, params={'node': d}).status_code == 401  # the P8b token, as every /api route

def test_lists_by_type_hold_every_node_of_the_type_by_name_with_its_same_type_parents(client):  # user 2026-11-15 (supervisor): the sidebar
    g = Graph(client)
    n = build(g)
    whole = {'nodes': {}, 'relations': {}}  # every node and relation: the union of the maps around each node
    for key in [*(n[key] for key, *_ in NODES), *filter(None, [g.holder])]:  # n also holds the papers
        body = ok(client.get(MAP, params={'node': key, 'depth': 4}))
        whole['nodes'].update((x['id'], x) for x in body['nodes'])
        whole['relations'].update((x['id'], x) for x in body['relations'])
    whole = {kind: list(found.values()) for kind, found in whole.items()}
    kind_of = {x['id']: x['type'] for x in whole['nodes']}
    up = {}  # subdirections (belongs_to between directions) and lineage (based_on); nothing nests problems or findings
    for r in whole['relations']:
        if (r['type'], kind_of[r['source']], kind_of[r['target']]) in {('belongs_to', 'direction', 'direction'), ('based_on', 'technique', 'technique')}:
            up.setdefault(r['source'], []).append(r['target'])
    lists = ok(client.get(f'{GRAPH}/nodes'))
    assert list(lists) == ['direction', 'problem', 'technique', 'finding'], lists
    for kind, found in lists.items():
        expected = [dict(x, parents=sorted(up.get(x['id'], []))) for x in sorted((x for x in whole['nodes'] if x['type'] == kind), key=lambda x: (x['name'].lower(), x['id']))]
        assert found == {'items': expected, 'more': 0}, kind
    assert any(x['parents'] for x in lists['direction']['items']) and any(x['parents'] for x in lists['technique']['items'])
    assert ok(client.get(f'{GRAPH}/nodes', params={'type': 'finding'})) == {'finding': lists['finding']}
    error(client.get(f'{GRAPH}/nodes', params={'type': 'paper'}), 422, 'validation_error')

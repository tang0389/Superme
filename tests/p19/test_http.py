"""Contract §6 HTTP (token as P8b): GET /api/v1/library/graph (depth), /graph/search?q=, /graph/nodes/{id}, /graph/log?before=&item= (P20b:
/graph/unsourced is gone; P20c: GET /graph/papers/{id} is gone, a node page also lists `cited` and each paper's authors, venue, updated_by and
updated_at); DELETE /graph/nodes/{id} and /graph/relations/{id} -> 204 (404 when missing). With nothing hidden the bodies equal what
library_graph_read returns (§5); errors use the house shape. §7: the two tools are listed and described."""
from __future__ import annotations

import json
from pathlib import Path

from .conftest import BASE, GRAPH, Graph, error, inside, items, ok, quoted
from .test_derived import build

NODE = {'id', 'type', 'name', 'aliases', 'description', 'kind', 'stage', 'condition', 'pages', 'evidence', 'created_by', 'updated_by', 'created_at', 'updated_at'}
RELATION = {'id', 'type', 'source', 'target', 'problem', 'condition', 'evidence', 'source_status', 'created_by', 'updated_by', 'created_at', 'updated_at'}
USER_ONLY = {'authors', 'venue', 'updated_by', 'updated_at'}  # P20c: per paper in the user's node details
OPENING = (Path(__file__).parent / 'fixtures/opening.txt').read_text()  # the first 250 characters of HEAD's (v16) INSTRUCTIONS
HEAD_BUILTIN_BYTES = 10322  # HEAD's nine built-in tools, name + description + inputSchema as compact UTF-8 JSON, measured from git archive HEAD

def as_agent(body):
    """P20c: a node page over HTTP is the Agent's page plus `cited` and, per paper, USER_ONLY; -> that page without them."""
    if 'cited' not in body:
        return body
    papers = [dict(x, paper={k: v for k, v in x['paper'].items() if k not in USER_ONLY}) for x in body['papers']['items']]
    assert all(set(x['paper']) >= USER_ONLY for x in body['papers']['items']), body['papers']
    return {**{k: v for k, v in body.items() if k != 'cited'}, 'papers': dict(body['papers'], items=papers)}

def test_http_reads_equal_the_agent_view_and_deletes_answer_204_or_404(client, folders):
    g = Graph(client)
    n = build(g)
    r = g.relate(n['clipcov'], 'solves', n['length'], evidence=quoted('Wiki', 'rl/dapo.md', 'the policy does not collapse into low entropy', anchor='Clip-Higher'))
    for path, arguments in (('', {}), ('?depth=4', {'depth': 4}), ('/search?q=clip', {'search': 'clip'}), (f"/nodes/{n['grpo']}", {'node': n['grpo']}),
                            (f"/nodes/{n['po']}", {'node': n['po']}), ('/log', {'log': True}), (f"/log?item={n['grpo']}", {'log': True, 'item': n['grpo']})):
        assert as_agent(ok(client.get(GRAPH + path))) == g.read(**arguments), path  # P20c: no /papers/{id}
    page = ok(client.get(f"{GRAPH}/nodes/{n['length']}"))
    assert set(page['node']) >= NODE and all(set(x) >= RELATION for x in items(page['incoming'])), page
    quoted_relation = next(x for x in items(page['incoming']) if x['id'] == r)
    assert set(quoted_relation['evidence']) == {'paper', 'location', 'quote'} and set(quoted_relation['source']) >= {'id', 'type', 'name', 'aliases'}
    [paper] = [x['paper'] for x in items(ok(client.get(f"{GRAPH}/nodes/{n['drgrpo']}"))['papers']) if x['paper']['id'] == n['drp']]  # P20c: node details
    assert set(paper) >= {'id', 'title', 'year', 'identifiers', 'authors', 'venue', 'locations', 'updated_by', 'updated_at'}, paper
    missing = '00000000-0000-4000-8000-000000000000'
    error(client.get(f'{GRAPH}/nodes/{missing}'), 404, 'not_found')
    for url in (f'{GRAPH}/nodes/{missing}', f'{GRAPH}/relations/{missing}'):
        error(client.delete(url), 404, 'not_found')
    count = len(ok(client.get(f'{GRAPH}/log'))['items'])
    assert client.delete(f'{GRAPH}/relations/{r}').status_code == 204 and client.delete(f"{GRAPH}/nodes/{n['grpo']}").status_code == 204
    assert r not in [x['id'] for x in items(ok(client.get(f"{GRAPH}/nodes/{n['length']}"))['incoming'])]
    error(client.get(f"{GRAPH}/nodes/{n['grpo']}"), 404, 'not_found')
    log = ok(client.get(f'{GRAPH}/log'))['items']
    assert [(x['client'], x['op'], x['item']) for x in log[:2]] == [('user', 'delete', n['grpo']), ('user', 'delete', r)] and len(log) == count == 50
    assert ok(client.get(GRAPH))['counts']['technique'] == 7 and ok(client.get(f'{GRAPH}/search', params={'q': 'Group Relative'}))['nodes'] == []

def test_graph_routes_need_the_token_and_the_tools_are_listed_and_described(sandbox, data_dir):
    from fastapi.testclient import TestClient
    from superme.app import create_app
    from superme.core.credentials import MemoryKeyring
    with TestClient(create_app(data_dir=inside(data_dir), keyring=MemoryKeyring(), enable_new_clients=True), base_url=BASE) as active:
        token = (data_dir / 'config/token').read_text().strip()
        assert active.get(GRAPH).status_code == 401 and active.delete(f'{GRAPH}/nodes/x').status_code == 401
        assert active.get(GRAPH, headers={'Authorization': f'Bearer {token}'}).json()['counts'] == dict.fromkeys(('direction', 'problem', 'technique', 'finding', 'paper', 'training_data', 'evaluation', 'result'), 0)  # P21
    from p11.conftest import Agent
    with TestClient(create_app(data_dir=inside(data_dir), require_token=False, keyring=MemoryKeyring(), enable_new_clients=True), base_url=BASE) as active:
        agent = Agent(active)
        tools, instructions = agent.tools(), agent.initialized['instructions']
    assert instructions[:250] == OPENING and 'graph' in instructions.lower()
    read, write = tools['library_graph_read'], tools['library_graph_write']
    assert {'search', 'node', 'paper', 'record', 'log', 'item', 'before', 'depth'} == set(read['inputSchema']['properties']), read  # P20b: no unsourced  # P21
    assert write['inputSchema']['required'] == ['op'] and write['inputSchema']['properties']['op']['enum'] == ['node', 'relation', 'paper', 'record', 'attach', 'result', 'delete']  # P21
    text = (read['description'] + ' ' + write['description']).lower()  # adapted: the write fields are spelled out in the description, not the schema
    for field in ('aliases', 'kind', 'stage', 'condition', 'pages', 'evidence', 'allow_similar', 'source', 'target', 'identifiers', 'locations', 'role'):
        assert field in text, field
    for word in ('concept', 'paper', 'direction', 'problem', 'technique', 'finding', 'belongs_to', 'outperforms', 'quote', 'allow_similar', 'hidden', 'log', 'arxiv'):
        assert word in text, word
    size = lambda tool: len(json.dumps({k: tool.get(k) for k in ('name', 'description', 'inputSchema')}, ensure_ascii=False, separators=(',', ':')).encode())  # noqa: E731
    builtin = {'memory_remember', 'memory_recall', 'memory_update', 'memory_topic', 'library_browse', 'library_read', 'library_search', 'skill_list', 'skill_read',
               'library_graph_read', 'library_graph_write'}
    assert builtin <= set(tools) and sum(size(tools[name]) for name in builtin) - HEAD_BUILTIN_BYTES <= 4096

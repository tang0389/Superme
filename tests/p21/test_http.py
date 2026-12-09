"""§6-§8 HTTP and tools: GET /graph/records/{id} (404 when missing) and DELETE /graph/results/{id} (204 logged as user, then 404); taking
a record off its last node deletes it; the UI node page's cited and Files' Show in graph count papers used by record attachments and
results; UI search lists only nodes while the Agent's also finds records; library_graph_write types the new fields, the two graph tools
grow at most 1250 bytes over 3354 (P20c's measure), the instructions keep their first 250 characters and name the new kinds; the tool set
is unchanged. In-process app, self-made Library in tmp_path."""
from __future__ import annotations

import json

from p19.test_http import OPENING
from p20c.conftest import lookup

from .conftest import GRAPH, ROW, error, http_log, ids, ok, ranking, results, where

BUILTIN = {'memory_remember', 'memory_recall', 'memory_update', 'memory_topic', 'library_browse', 'library_read', 'library_search', 'skill_list', 'skill_read',
           'library_graph_read', 'library_graph_write', 'library_wiki_read', 'library_wiki_write'}

def size(tool):  # adapted: P20c's measure is description plus compact inputSchema, UTF-8 (3354 at HEAD, checked on git archive HEAD)
    return len(tool['description'].encode()) + len(json.dumps(tool['inputSchema'], ensure_ascii=False, separators=(',', ':')).encode())

def test_record_pages_result_deletes_cited_papers_and_the_graph_tools(g, client, folders):
    t, x = g.node('technique', 'DAPO'), g.node('technique', 'Holder')
    pa = g.made('paper', title='DAPO', locations=[where('Wiki', 'papers/dapo.pdf')], node=x, role='proposes')
    pb = g.made('paper', title='Table paper', locations=[where('Wiki', 'papers/table.pdf')], node=x, role='applies')
    mix = g.record('training_data', 'dataset', 'DAPO-Math-17K', t, 'rl', evidence={'paper': pa})
    aime = g.record('evaluation', 'benchmark', 'AIME 2024', t, 'evaluated_on')
    r = g.result(t, aime, 'avg@32', 32.5, evidence={'paper': pb, **ROW})
    assert {pa, pb} <= {c['paper']['id'] for c in ok(client.get(f'{GRAPH}/nodes/{t}'))['cited']}
    wiki = folders['Wiki']['id']
    assert (lookup(client, wiki, 'papers/dapo.pdf'), lookup(client, wiki, 'papers/table.pdf')) == ({pa: {x, t}}, {pb: {x, t}})
    page = ok(client.get(f'{GRAPH}/records/{aime}'))
    assert page['record']['id'] == aime and ranking(page) == ranking(g.read(record=aime)) == {'avg@32': [(t, 32.5)]}
    missing = '00000000-0000-4000-8000-000000000000'
    error(client.get(f'{GRAPH}/records/{missing}'), 404, 'not_found')
    assert client.delete(f'{GRAPH}/results/{r}').status_code == 204 and results(g.read(node=t)) == {}
    error(client.delete(f'{GRAPH}/results/{r}'), 404, 'not_found')
    assert [(e['client'], e['op'], e['kind'], e['item']) for e in http_log(client)[:1]] == [('user', 'delete', 'result', r)]
    [held] = [a['attachment'] for a in ok(client.get(f'{GRAPH}/nodes/{t}'))['records']['items'] if a['record']['id'] == mix]
    assert client.delete(f'{GRAPH}/attachments/{held}').status_code == 204 and 'not found' in g.missing(record=mix)
    assert ids(g.read(search='AIME')['records']) == [aime]  # the UI lists only nodes from its search (frontend p21-graph)
    tools, instructions = g.agent.tools(), g.agent.initialized['instructions']
    read, write = tools['library_graph_read'], tools['library_graph_write']
    props = write['inputSchema']['properties']
    assert {'record', 'result'} <= set(props['op']['enum']) and 'record' in read['inputSchema']['properties']
    assert [props[k]['type'] for k in ('value', 'setting', 'lower_is_better', 'derived_from', 'overlaps', 'adopts')] == ['number', 'object', 'boolean', 'array', 'array', 'array']
    assert size(read) + size(write) <= 3354 + 1250 and {n for n in tools if n.startswith(('library_', 'memory_', 'skill_'))} == BUILTIN
    assert instructions[:250] == OPENING and all(word in instructions.lower() for word in ('training data', 'evaluations', 'results'))
    text = write['description'].lower()  # §2: what counts as training data, and test-time methods are technique nodes
    assert 'dev set' in text  # adapted: "validation sets used for model selection" is written "dev sets too"
    assert any(word in text for word in ('verifier', 'self-correct', 'test-time', 'test time')), text

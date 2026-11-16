"""§2 HTTP and §3 over the real /mcp route: a file lists the paper records whose locations resolve to it (two on one file, a moved file found
by content, a hidden path) with the nodes using them (attached, cited by the node or a relation; hidden ones marked); a paper is made only on a
node with a role; deleting a node, an attachment or a relation, or changing evidence, takes the papers nothing uses any more into that record's
cascade and leaves the file; an Agent's write that would take a paper hidden from it is refused, the user's delete takes it (user
2026-11-16, supervisor). In-process app, self-made Library in tmp_path."""
from __future__ import annotations

from .conftest import CLIPQ, GRAPH, PRIVATE, Graph, hide, http_log, items, lookup, ok, where

DAPO_PDF = [where('Wiki', 'papers/dapo.pdf')]

def test_a_file_lists_the_paper_records_that_resolve_to_it_with_the_nodes_using_them(client, folders, lib):
    g, wiki, shelf = Graph(client), folders['Wiki']['id'], folders['Shelf']['id']
    t, u = g.node('technique', 'DAPO'), g.node('technique', 'GRPO')
    pr, secret = g.node('problem', 'Entropy collapse', evidence=CLIPQ), g.node('problem', 'Entropy drops early', evidence=PRIVATE)
    pa = g.made('paper', title='DAPO', locations=DAPO_PDF, node=t, role='proposes')
    pb = g.made('paper', title='DAPO, the long version', locations=DAPO_PDF, node=u, role='improves')  # §3: two papers on one file
    assert g.write('node', id=pr, evidence={'paper': pb, **CLIPQ})['status'] == 'updated'
    g.relate(t, 'solves', pr, evidence={'paper': pb})
    pc = g.made('paper', title='Private notes', locations=[where('Wiki', 'private/notes.md')], identifiers=[{'type': 'arxiv', 'value': '2501.00001'}], node=secret, role='evaluates')
    hide(client, folders['Wiki'], 'private')
    taken = g.write('paper', title='Private notes', identifiers=[{'type': 'arxiv', 'value': '2501.00001'}], node=t, role='applies')  # supervisor (review): a hidden paper is never attached by its identifier
    assert taken['status'] == 'exists' and 'attachment' not in taken, taken
    assert lookup(client, wiki, 'papers/dapo.pdf') == {pa: {t}, pb: {u, pr, t}}
    [record] = items(ok(client.get(f'{GRAPH}/papers', params={'folder': wiki, 'path': 'private/notes.md'})))
    assert record['paper']['id'] == pc and [(u['node']['id'], u['node']['type'], u['role'], u['node'].get('hidden')) for u in record['uses']] == [(secret, 'problem', 'evaluates', True)], record
    (lib / 'Wiki/papers/dapo.pdf').rename(lib / 'Shelf/DAPO 2025.pdf')
    assert lookup(client, shelf, 'DAPO 2025.pdf') == {pa: {t}, pb: {u, pr, t}}  # found again by content, asked at the new place first
    assert lookup(client, wiki, 'papers/dapo.pdf') == {} and lookup(client, wiki, 'rl/grpo.md') == {}
    for params in ({}, {'folder': wiki}, {'path': 'rl/grpo.md'}):
        assert client.get(f'{GRAPH}/papers', params=params).status_code == 422, params
    assert client.get(f'{GRAPH}/papers/{pa}').status_code in (404, 405)  # the paper page is gone; P20c closeout: so is the user's paper DELETE

def test_a_paper_is_made_on_a_node_and_goes_with_the_last_thing_using_it(client, folders, lib):
    g, wiki = Graph(client), folders['Wiki']['id']
    pdf = (lib / 'Wiki/papers/dapo.pdf').read_bytes()
    t, u, v = g.node('technique', 'DAPO'), g.node('technique', 'GRPO'), g.node('technique', 'PPO')
    pr = g.node('problem', 'Entropy collapse', evidence=CLIPQ)
    count = len(g.everything())
    failed, text = g.call('library_graph_write', {'op': 'paper', 'title': 'Loose notes', 'locations': DAPO_PDF})  # raw: p19's Graph now adds a node
    assert failed and 'a paper needs a node' in text.lower(), text
    g.refused('paper', title='Loose notes', locations=DAPO_PDF, node=t)  # no role
    assert len(g.everything()) == count and lookup(client, wiki, 'papers/dapo.pdf') == {}
    line = g.agent.tools()['library_graph_write']['description'].split('paper {', 1)[1].split('attach {', 1)[0]
    assert 'node' in line and 'role' in line, line  # adapted: the paper line states the rule (not the error text)
    paper = lambda title, node, role: g.made('paper', title=title, locations=DAPO_PDF, node=node, role=role)  # noqa: E731
    attachment = lambda node, p: next(a['attachment'] for a in items(g.read(node=node)['papers']) if a['paper']['id'] == p)  # noqa: E731
    def last(op, kind, item, gone, kept=()):
        record = ok(client.get(f'{GRAPH}/log'))['items'][0]  # the UI's log: the Agent's leaves out records with a hidden location
        papers = {x['id'] for x in record['cascade'] or [] if x['kind'] == 'paper'}  # the cascade also lists the node's attachments
        assert (record['op'], record['kind'], record['item']) == (op, kind, item) and gone in papers and not set(kept) & papers, record
    on_u, by_rel, by_ev = paper('On GRPO', u, 'proposes'), paper('Cited by a relation', v, 'proposes'), paper('Cited by a problem', u, 'improves')
    assert sorted((a['role'], a['paper']['id']) for a in items(g.read(node=u)['papers'])) == [('improves', by_ev), ('proposes', on_u)]
    only, shared, private = paper('Only on DAPO', t, 'proposes'), paper('Shared', t, 'improves'), g.made(
        'paper', title='Private notes', locations=[where('Wiki', 'private/notes.md')], node=t, role='proposes')
    g.made('attach', paper=shared, node=v, role='improves')
    r = g.relate(t, 'based_on', v, evidence={'paper': by_rel})
    assert g.write('node', id=pr, evidence={'paper': by_ev, **CLIPQ})['status'] == 'updated'
    assert g.write('delete', kind='attachment', id=(a := attachment(u, on_u)))['status'] == 'deleted'
    last('delete', 'attachment', a, on_u)
    for p, node in ((by_rel, v), (by_ev, u)):  # still cited: stays
        assert g.write('delete', kind='attachment', id=attachment(node, p))['status'] == 'deleted' and g.read(paper=p)['paper']['id'] == p
    assert g.write('delete', kind='relation', id=r)['status'] == 'deleted'
    last('delete', 'relation', r, by_rel)
    assert g.write('node', id=pr, evidence=CLIPQ)['status'] == 'updated'
    last('update', 'node', pr, by_ev)
    hide(client, folders['Wiki'], 'private')
    count = len(http_log(client))  # supervisor (user 2026-11-16, choice B): an Agent never takes a paper it cannot see; nothing is written
    assert 'only the user can delete this' in g.refused('delete', kind='node', id=t) and len(http_log(client)) == count
    assert client.delete(f'{GRAPH}/nodes/{t}').status_code == 204  # the user's delete takes it
    last('delete', 'node', t, only, kept=[shared])
    assert private in {x['id'] for x in http_log(client)[0]['cascade'] if x['kind'] == 'paper'} and lookup(client, wiki, 'private/notes.md') == {}
    for p in (on_u, by_rel, by_ev, only):
        assert 'not found' in g.missing(paper=p)
    assert lookup(client, wiki, 'papers/dapo.pdf') == {shared: {v}} and (lib / 'Wiki/papers/dapo.pdf').read_bytes() == pdf
    held = next(x['attachment'] for x in items(ok(client.get(f'{GRAPH}/nodes/{v}'))['papers']) if x['paper']['id'] == shared)
    assert client.delete(f'{GRAPH}/attachments/{held}').status_code == 204 and lookup(client, wiki, 'papers/dapo.pdf') == {}  # supervisor (user 2026-11-16): taken off its last node
    from sqlalchemy import insert  # supervisor (user 2026-11-16): a paper left unused before P20c is cleared at start and logged
    from superme.core.store import graph_papers
    graph = client.app.state.library.graph
    with graph.store.transaction(write=True) as connection:
        connection.execute(insert(graph_papers).values(id='legacy', title='Old unused', title_key='old unused', authors=[], year=None, venue=None,
                                                       locations=[], created_by='codex', updated_by='codex', created_at='2026-11-01T00:00:00Z', updated_at='2026-11-01T00:00:00Z'))
    assert graph.tidy() == 1 and graph.tidy() == 0
    record = http_log(client)[0]
    assert (record['client'], record['op'], record['kind'], record['item']) == ('superme', 'delete', 'paper', 'legacy'), record

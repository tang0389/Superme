"""Contract §2 / §3 papers over the real /mcp route: identifier normalisation (arXiv prefix and version, the arXiv DOI folded into arxiv, DOI
prefix and case), one paper per identifier (`exists`), Zotero candidates for papers without identifiers, attachments with the node type's roles."""
from __future__ import annotations

from .conftest import Graph, items, where

DAPO = 'DAPO: An Open-Source LLM Reinforcement Learning System at Scale'
PPO = 'Proximal Policy Optimization Algorithms'

def ident(kind, value):
    return {'type': kind, 'value': value}

def test_identifiers_are_normalised_and_belong_to_one_paper(client, folders):
    g = Graph(client)
    a = g.write('paper', title=DAPO, authors=['Qiying Yu', 'Zheng Zhang'], year=2025, venue='arXiv', locations=[where('Wiki', 'papers/dapo.pdf')],
                identifiers=[ident('arxiv', 'arXiv:2503.14476v2'), ident('url', 'https://dapo-sia.github.io/')])
    assert a['status'] == 'created' and set(a['paper']) >= {'id', 'title', 'year', 'identifiers'}, a
    assert sorted((i['type'], i['value']) for i in a['paper']['identifiers']) == [('arxiv', '2503.14476'), ('url', 'https://dapo-sia.github.io/')], a
    heads = {key: g.write('paper', title=title, identifiers=[ident(kind, value)])['paper'] for key, title, kind, value in (
        ('math', 'DeepSeekMath', 'doi', '10.48550/arXiv.2402.03300'), ('acl', 'An ACL paper', 'doi', 'https://doi.org/10.18653/V1/2020.ACL-MAIN.463'),
        ('old', 'An old-style preprint', 'arxiv', 'arXiv:hep-th/9901001v3'))}
    assert {key: head['identifiers'] for key, head in heads.items()} == {'math': [ident('arxiv', '2402.03300')], 'acl': [ident('doi', '10.18653/v1/2020.acl-main.463')],
                                                                         'old': [ident('arxiv', 'hep-th/9901001')]}
    count = len(g.everything())
    owner = {'a': a['paper']['id'], **{key: head['id'] for key, head in heads.items()}}
    for key, given in (('a', [ident('arxiv', '2503.14476')]), ('a', [ident('arxiv', 'arXiv:2503.14476v1')]), ('a', [ident('doi', '10.48550/ARXIV.2503.14476')]),
                       ('a', [ident('arxiv', '2601.00001'), ident('doi', 'https://doi.org/10.48550/arXiv.2503.14476')]), ('math', [ident('arxiv', '2402.03300v3')]),
                       ('acl', [ident('doi', '10.18653/v1/2020.acl-main.463')]), ('old', [ident('arxiv', 'hep-th/9901001')])):
        value = g.write('paper', title='Another title entirely', identifiers=given)
        assert value['status'] == 'exists' and value['paper']['id'] == owner[key], (given, value)
    failed, value = g.call('library_graph_write', {'op': 'paper', 'id': owner['math'], 'identifiers': [ident('arxiv', '2503.14476')]})
    assert failed or value['status'] == 'exists', value
    assert [p['id'] for p in items(g.read(search='2503.14476')['papers'])] == [owner['a']] and len(g.everything()) == count
    for fields in ({'title': 't' * 301}, {'title': ''}, {'title': 'Crowded', 'authors': [f'Author {n}' for n in range(51)]}):
        g.refused('paper', **fields)
    page = g.read(paper=owner['a'])
    assert set(page) == {'paper', 'attachments'} and [(a['node']['id'], a['role']) for a in items(page['attachments'])] == [(g.holder, 'applies')], page  # P20c
    head = page['paper']
    assert (head['title'], head['authors'], head['year'], head['venue'], head['created_by']) == (DAPO, ['Qiying Yu', 'Zheng Zhang'], 2025, 'arXiv', 'codex'), head
    assert [(loc['folder'], loc['path']) for loc in head['locations']] == [('Wiki', 'papers/dapo.pdf')] and 'missing' not in head['locations'][0]
    edited = g.write('paper', id=owner['a'], venue='NeurIPS 2025')
    assert edited['status'] == 'updated' and g.read(paper=owner['a'])['paper']['venue'] == 'NeurIPS 2025'
    assert g.write('delete', kind='paper', id=owner['a'])['status'] == 'deleted'
    again = g.write('paper', title=DAPO, identifiers=[ident('arxiv', '2503.14476')])
    assert again['status'] == 'created' and again['paper']['id'] != owner['a'], again  # the identifier left with its paper

def test_papers_without_identifiers_get_zotero_candidates_and_allow_similar_creates(client):
    g = Graph(client)
    ppo = g.made('paper', title=PPO, year=2017, authors=['John Schulman', 'Filip Wolski'])
    count = len(g.everything())
    for fields in ({'title': 'proximal  policy optimization ALGORITHMS', 'year': 2018, 'authors': ['J. Schulman']}, {'title': PPO},
                   {'title': PPO, 'year': 2016, 'authors': ['Filip Wolski', 'Alec Radford']}, {'title': PPO, 'authors': ['John Schulman']}):
        value = g.write('paper', **fields)
        assert value['status'] == 'similar' and 'paper' not in value and ppo in [s['id'] for s in value['similar']], (fields, value)
    assert len(g.everything()) == count
    apart = [g.made('paper', title=PPO, year=2019, authors=['John Schulman']),  # two years apart
             g.made('paper', title=PPO, year=2017, authors=['Alec Radford']),  # no author in common
             g.made('paper', title='Trust Region Policy Optimization', year=2015, authors=['John Schulman'])]  # another title
    forced = g.write('paper', title=PPO, allow_similar=True)
    assert forced['status'] == 'created', forced  # §3 papers: allow_similar creates (candidates are listed only for nodes)
    listed = g.write('paper', title=PPO, year=2017, authors=['John Schulman'], identifiers=[ident('arxiv', '1707.06347')])
    assert listed['status'] == 'created', listed  # with an identifier only the identifier decides
    assert len(g.everything()) == count + 2 * (len(apart) + 2) and g.read()['counts']['paper'] == 6  # P20c: each paper with its attachment

def test_attachments_take_the_roles_of_the_node_type(client):
    g = Graph(client)
    d, t = g.node('direction', 'Policy optimization'), g.node('technique', 'DAPO')
    p, f = g.node('problem', 'Entropy collapse'), g.node('finding', 'Entropy falls early', condition='GRPO on Qwen2.5-7B')
    pa, pb = g.made('paper', title=DAPO, year=2025), g.made('paper', title='The Entropy Mechanism of RL for Reasoning LMs', year=2025)
    made = {(node, role): g.made('attach', paper=pa, node=node, role=role) for node, role in (
        (t, 'proposes'), (t, 'improves'), (d, 'surveys'), (p, 'evaluates'), (p, 'applies'), (f, 'supports'))}
    made[f, 'refutes'] = g.made('attach', paper=pb, node=f, role='refutes')
    count = len(g.everything())
    for node, role in ((t, 'supports'), (f, 'proposes'), (d, 'refutes'), (p, 'cites'), (t, '')):
        g.refused('attach', paper=pa, node=node, role=role)
    g.refused('attach', paper='00000000-0000-4000-8000-000000000000', node=t, role='proposes')
    again = g.write('attach', paper=pa, node=t, role='proposes')
    assert again['status'] == 'exists' and again['attachment'] == made[t, 'proposes'], again  # adapted: the attachment id
    assert len(g.everything()) == count
    page = g.read(node=t)
    assert sorted((a['role'], a['paper']['id'], a['attachment']) for a in items(page['papers'])) == [
        ('improves', pa, made[t, 'improves']), ('proposes', pa, made[t, 'proposes'])], page['papers']
    finding = g.read(node=f)['derived']
    assert [x['id'] for x in items(finding['supported_by'])] == [pa] and [x['id'] for x in items(finding['refuted_by'])] == [pb], finding
    attached = items(g.read(paper=pa)['attachments'])
    assert sorted((a['node']['id'], a['role']) for a in attached) == sorted([*(k for k in made if k != (f, 'refutes')), (g.holder, 'applies')]), attached  # P20c
    assert g.write('delete', kind='attachment', id=made[t, 'improves'])['status'] == 'deleted'
    assert [a['role'] for a in items(g.read(node=t)['papers'])] == ['proposes'] and len(items(g.read(paper=pa)['attachments'])) == 6  # P20c: and the holder's
    [record] = g.log()['items'][:1]
    assert (record['op'], record['kind'], record['item'], record['after']) == ('delete', 'attachment', made[t, 'improves'], None), record

"""Contract §5 over the real /mcp route: the overview tree (depth 2 by default, at most 4) with counts, search over names, aliases, descriptions,
titles and identifiers, and the derived lists of a node page: technique alternatives, foundations (depth 2 by default), followups and team
followups; direction children, members by type and foundations; problem solved_by, caused_by, revealed_by; finding inspires, supported_by,
refuted_by. Built on a small RL post-training graph."""
from __future__ import annotations

from .conftest import Graph, items

NODES = [('root', 'direction', 'Reinforcement learning for LLMs', {}), ('po', 'direction', 'Policy optimization', {}), ('clip', 'direction', 'Clipping', {}),
         ('asym', 'direction', 'Asymmetric clipping', {}), ('upper', 'direction', 'Upper clip bound', {}), ('agents', 'direction', 'Agentic RL', {}),
         ('reinforce', 'technique', 'REINFORCE', {'kind': 'method', 'stage': 'training'}), ('ppo', 'technique', 'Proximal Policy Optimization', {}),
         ('grpo', 'technique', 'Group Relative Policy Optimization', {'aliases': ['GRPO']}), ('dapo', 'technique', 'DAPO', {}),
         ('drgrpo', 'technique', 'Dr. GRPO', {}), ('r1', 'technique', 'DeepSeek-R1 RL recipe', {}), ('clipcov', 'technique', 'Clip-Cov', {}),
         ('entropy', 'problem', 'Entropy collapse', {'description': 'Policy entropy falls and exploration stops.'}), ('length', 'problem', 'Length bias', {}),
         ('finding', 'finding', 'Responses grow longer under sequence-level normalisation', {'condition': 'Qwen2.5-Math-7B, R1-Zero training'})]
EDGES = [('po', 'belongs_to', 'root'), ('clip', 'belongs_to', 'po'), ('asym', 'belongs_to', 'clip'), ('upper', 'belongs_to', 'asym'),
         *[(key, 'belongs_to', 'po') for key in ('ppo', 'grpo', 'dapo', 'clipcov', 'entropy', 'length', 'finding')],
         ('ppo', 'based_on', 'reinforce'), ('grpo', 'based_on', 'ppo'), ('dapo', 'based_on', 'grpo'), ('drgrpo', 'based_on', 'grpo'), ('r1', 'based_on', 'grpo'),
         ('dapo', 'solves', 'entropy'), ('clipcov', 'solves', 'entropy'), ('dapo', 'solves', 'length'), ('drgrpo', 'solves', 'length'),
         ('grpo', 'causes', 'length'), ('finding', 'reveals', 'length'), ('finding', 'inspires', 'drgrpo')]
PAPERS = [('math', 'DeepSeekMath: Pushing the Limits of Mathematical Reasoning', ['Zhihong Shao', 'Peiyi Wang', 'Daya Guo'], '2402.03300', [('grpo', 'proposes')]),
          ('r1p', 'DeepSeek-R1: Incentivizing Reasoning Capability via RL', ['Daya Guo', 'Dejian Yang'], '2501.12948', [('r1', 'proposes')]),
          ('dapop', 'DAPO: An Open-Source LLM RL System at Scale', ['Qiying Yu', 'Zheng Zhang'], '2503.14476', [('dapo', 'proposes')]),
          ('drp', 'Understanding R1-Zero-Like Training', ['Zichen Liu', 'Changyu Chen'], '2503.20783', [('drgrpo', 'proposes'), ('finding', 'supports')]),
          ('rebut', 'Length is not the point', ['Ana Ortiz'], None, [('finding', 'refutes')])]

def build(g):
    n = {key: g.node(kind, name, **extra) for key, kind, name, extra in NODES}
    for source, kind, target in EDGES:
        g.relate(n[source], kind, n[target])
    for key, title, authors, arxiv, attached in PAPERS:
        n[key] = g.made('paper', title=title, authors=authors, year=2025, **({'identifiers': [{'type': 'arxiv', 'value': arxiv}]} if arxiv else {}))
        for node, role in attached:
            g.made('attach', paper=n[key], node=n[node], role=role)
    return n

def derived(g, node, **arguments):
    page = g.read(node=node, **arguments)
    assert set(page) == {'node', 'papers', 'records', 'outgoing', 'incoming', 'derived'} | ({'results'} if page['node']['type'] == 'technique' else set()), page  # P21
    return {key: sorted(x['id'] for x in items(value)) for key, value in page['derived'].items()}

def ids(n, *keys):
    return sorted(n[key] for key in keys)

def test_technique_pages_derive_alternatives_foundations_followups_and_team_followups(client):
    g = Graph(client)
    n = build(g)
    dapo, drgrpo, grpo = derived(g, n['dapo']), derived(g, n['drgrpo']), derived(g, n['grpo'])
    assert set(dapo) == {'alternatives', 'foundations', 'followups', 'team_followups', 'spawned_directions'}, dapo  # P21
    assert (dapo['alternatives'], drgrpo['alternatives'], derived(g, n['clipcov'])['alternatives']) == (ids(n, 'clipcov', 'drgrpo'), ids(n, 'dapo'), ids(n, 'dapo'))
    assert dapo['foundations'] == ids(n, 'grpo', 'ppo') and drgrpo['foundations'] == ids(n, 'grpo', 'ppo')
    for depth in (3, 4):
        assert derived(g, n['dapo'], depth=depth)['foundations'] == ids(n, 'grpo', 'ppo', 'reinforce')
    assert derived(g, n['dapo'], depth=1)['foundations'] == ids(n, 'grpo')
    assert (grpo['followups'], grpo['team_followups'], grpo['foundations'], grpo['alternatives']) == (ids(n, 'dapo', 'drgrpo', 'r1'), ids(n, 'r1'), ids(n, 'ppo', 'reinforce'), [])
    assert (dapo['followups'], dapo['team_followups']) == ([], [])
    page = g.read(node=n['grpo'])
    assert sorted((r['type'], r['source']['id']) for r in items(page['incoming'])) == sorted(('based_on', n[k]) for k in ('dapo', 'drgrpo', 'r1'))
    assert sorted((r['type'], r['target']['id']) for r in items(page['outgoing'])) == sorted([('based_on', n['ppo']), ('causes', n['length']), ('belongs_to', n['po'])])
    assert [(a['role'], a['paper']['id']) for a in items(page['papers'])] == [('proposes', n['math'])]
    assert {i['type']: i['value'] for i in items(page['papers'])[0]['paper']['identifiers']} == {'arxiv': '2402.03300'}

def test_direction_problem_and_finding_pages_the_overview_tree_and_search(client):
    g = Graph(client)
    n = build(g)
    po = derived(g, n['po'])
    assert set(po) == {'children', 'problems', 'techniques', 'findings', 'foundations'}, po
    assert po == {'children': ids(n, 'clip'), 'problems': ids(n, 'entropy', 'length'), 'techniques': ids(n, 'ppo', 'grpo', 'dapo', 'clipcov'),
                  'findings': ids(n, 'finding'), 'foundations': ids(n, 'ppo')}, po
    assert derived(g, n['root']) == {'children': ids(n, 'po'), 'problems': [], 'techniques': [], 'findings': [], 'foundations': []}
    assert derived(g, n['length']) == {'solved_by': ids(n, 'dapo', 'drgrpo'), 'caused_by': ids(n, 'grpo'), 'revealed_by': ids(n, 'finding')}
    assert derived(g, n['finding']) == {'inspires': ids(n, 'drgrpo'), 'supported_by': ids(n, 'drp'), 'refuted_by': ids(n, 'rebut')}
    tree = lambda node: [node['id'], sorted((tree(child) for child in node.get('children') or []), key=str)]  # noqa: E731
    view = g.read()
    assert view['counts'] == {'direction': 6, 'problem': 2, 'technique': 8, 'finding': 1, 'paper': 6, 'training_data': 0, 'evaluation': 0, 'result': 0}, view['counts']  # P20b: plus the fixture source; P20c: and holder  # P21
    assert sorted((tree(d) for d in view['directions']), key=str) == sorted([[n['root'], [[n['po'], []]]], [n['agents'], []]], key=str), view['directions']
    deep = [n['root'], [[n['po'], [[n['clip'], [[n['asym'], []]]]]]]]
    assert sorted((tree(d) for d in g.read(depth=4)['directions']), key=str) == sorted([deep, [n['agents'], []]], key=str)
    found = lambda text: (sorted(x['id'] for x in items(g.read(search=text)['nodes'])), sorted(x['id'] for x in items(g.read(search=text)['papers'])))  # noqa: E731
    assert found('CLIP') == (ids(n, 'clip', 'asym', 'upper', 'clipcov'), [])
    assert found('grpo') == (ids(n, 'grpo', 'drgrpo'), []) and found('exploration stops') == (ids(n, 'entropy'), [])
    assert found('deepseek') == (ids(n, 'r1'), ids(n, 'math', 'r1p')) and found('2503.20783') == ([], ids(n, 'drp'))
    for n_ in range(21):
        g.node('technique', f'Clip variant number {n_:02d}', allow_similar=True)
    assert len(items(g.read(search='clip')['nodes'])) == 20

"""Contract §4 ranking: the nine Ranking fields are range-checked (422, CAS 409, nothing changed); Reciprocal rank fusion weights and
Top K change what recall returns; recency decay follows the last change or use with Recency weight and Half-life, and pinned entries
do not decay. Keyword and graph routes only (FakeAI generation endpoint); time is moved in SQLite while the backend is stopped."""
from __future__ import annotations

from .conftest import BODY, CF_URL, CLOUDFLARE, RANKING, RETRIEVAL, Agent, age, connect, create, error, explain, get, patch, rank, retrieval, settle, turn_on

BAD = [{'keyword_weight': 1.5}, {'semantic_weight': -0.1}, {'graph_weight': 1.01}, {'max_depth': 0}, {'max_depth': 3}, {'entity_threshold': 0.49},
       {'duplicate_threshold': 1.0}, {'recency_weight': 1.5}, {'half_life_days': 6}, {'half_life_days': 3651}, {'top_k': 0}, {'top_k': 21},
       {'top_k': 'five'}, {'min_similarity': -0.1}, {'min_similarity': 0.95}, {'unknown': 1}]

def test_ranking_is_validated_and_weights_and_top_k_change_what_recall_returns(start, fake):
    fake.extract['rankgraph'] = {'entities': [{'name': 'Zephyrine', 'type': 'tool', 'aliases': ['西风']}], 'relationships': []}
    with start() as active:
        key = create(active, title='rankkey Zephyrine release notes', approach=f'Read the Zephyrine changelog first. {BODY}', scope='rank')
        node = create(active, title='rankgraph 西风格式化工具的缓存', approach=f'清理缓存目录后重启。{BODY}', scope='rank')
        before = retrieval(active)
        for bad in BAD:
            error(active.put(f'{RETRIEVAL}/ranking', json={'expected_version': before['version'], **RANKING, **bad}), 422, 'validation_error')
        error(active.put(f'{RETRIEVAL}/ranking', json={'expected_version': before['version'] + 7, **RANKING, 'top_k': 6}), 409, 'version_conflict')
        assert retrieval(active) == before
        turn_on(active, 'graph', (connect(active, 'cloudflare', CF_URL, CLOUDFLARE), 'llama'))
        settle(active, graph=2)
        agent = Agent(active)
        assert agent.recall(query='Zephyrine')[0] == [key['id'], node['id']]  # keyword 1.0 outweighs graph 0.3
        semantic, reranked, order, lanes = explain(active, query='Zephyrine')  # §4 debugging: the lane behind each entry
        assert (semantic, reranked, order) == (False, False, [key['id'], node['id']])
        assert (lanes[key['id']]['keyword'], lanes[key['id']]['graph'], lanes[node['id']]['keyword'], lanes[node['id']]['semantic']) == ({'rank': 1}, None, None, None)
        assert lanes[node['id']]['graph']['rank'] == 1 and lanes[key['id']]['final'] > lanes[node['id']]['final'] and get(active, key)['use_count'] == 0
        rank(active, keyword_weight=0.2, graph_weight=1.0)
        assert agent.recall(query='Zephyrine')[0] == [node['id'], key['id']]
        rank(active, top_k=1)
        assert agent.recall(query='Zephyrine')[0] == [node['id']]

def test_recency_decay_follows_the_last_change_or_use_and_spares_pinned_entries(start, data_dir):
    with start() as active:
        old = create(active, title='frobnicate the build cache', approach=f'frobnicate frobnicate {BODY}', scope='decay')
        pinned = patch(active, create(active, title='frobnicate the asset cache', approach=f'frobnicate frobnicate {BODY}', scope='decay'), pinned=True)
        recent = create(active, title='Notes on the release process for desktop builds', scope='decay',
                        approach=f'Among many other steps we frobnicate once near the end of a long checklist about signing and uploading. {BODY}')
    for item in (old, pinned):
        age(data_dir, item, 730)
    with start() as active:
        agent = Agent(active)
        ids = agent.recall(query='frobnicate')[0]
        assert ids.index(recent['id']) < ids.index(old['id'])  # defaults: Recency weight 0.3, Half-life 90 days
        rank(active, recency_weight=0.0)
        assert agent.recall(query='frobnicate')[0][-1] == recent['id']  # no decay: the keyword rank alone
        rank(active, recency_weight=1.0, half_life_days=7)
        assert agent.recall(query='frobnicate')[0] == [pinned['id'], recent['id'], old['id']]  # pinned entries do not decay
        agent.do('memory_recall', id=old['id'])  # a use counts like a change
        ids = agent.recall(query='frobnicate')[0]
        assert ids.index(old['id']) < ids.index(recent['id'])

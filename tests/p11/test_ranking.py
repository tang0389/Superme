"""Contract §4 ranking: the seven Ranking fields (P18: nine before) are range-checked (422, CAS 409, nothing changed); Reciprocal rank fusion weights and
Top K change what recall returns; recency decay follows the last change or use with Recency weight and Half-life, and pinned entries
do not decay. Keyword and semantic routes only (FakeAI embedding endpoint; P18 removed the graph route and its three fields, which
are now unknown and refused); time is moved in SQLite while the backend is stopped."""
from __future__ import annotations

from .conftest import BODY, CF_URL, CLOUDFLARE, RANKING, RETRIEVAL, Agent, age, connect, create, error, explain, get, patch, rank, retrieval, settle, turn_on

BAD = [{'keyword_weight': 1.5}, {'semantic_weight': -0.1}, {'graph_weight': 0.3}, {'max_depth': 2}, {'entity_threshold': 0.75},  # P18: removed fields
       {'duplicate_threshold': 1.0}, {'recency_weight': 1.5}, {'half_life_days': 6}, {'half_life_days': 3651}, {'top_k': 0}, {'top_k': 21},
       {'top_k': 'five'}, {'min_similarity': -0.1}, {'min_similarity': 0.95}, {'unknown': 1}]

def test_ranking_is_validated_and_weights_and_top_k_change_what_recall_returns(start):
    with start() as active:  # P18: key is found by the keyword lane only (FakeAI cosine 0.06), node by the semantic lane only (0.25)
        key = create(active, title='rankkey 西风 release notes', approach=f'Read the 西风 changelog before the pytest run. {BODY}', scope='rank')
        node = create(active, title='ranknode 风向西的格式化工具缓存', approach=f'清理缓存目录后重启。{BODY}', scope='rank')
        before = retrieval(active)
        for bad in BAD:
            error(active.put(f'{RETRIEVAL}/ranking', json={'expected_version': before['version'], **RANKING, **bad}), 422, 'validation_error')
        error(active.put(f'{RETRIEVAL}/ranking', json={'expected_version': before['version'] + 7, **RANKING, 'top_k': 6}), 409, 'version_conflict')
        assert retrieval(active) == before
        turn_on(active, 'semantic', (connect(active, 'cloudflare', CF_URL, CLOUDFLARE), 'qwen3'))
        settle(active, semantic=2)
        agent = Agent(active)
        assert agent.recall(query='西风')[0] == [key['id'], node['id']]  # keyword 1.0 outweighs semantic 0.6
        semantic, reranked, order, lanes = explain(active, query='西风')  # §4 debugging: the lane behind each entry
        assert (semantic, reranked, order) == (True, False, [key['id'], node['id']])
        assert (lanes[key['id']]['keyword'], lanes[key['id']]['semantic'], lanes[node['id']]['keyword']) == ({'rank': 1}, None, None)
        assert lanes[node['id']]['semantic']['rank'] == 1 and lanes[key['id']]['final'] > lanes[node['id']]['final'] and get(active, key)['use_count'] == 0
        rank(active, keyword_weight=0.2, semantic_weight=1.0)
        assert agent.recall(query='西风')[0] == [node['id'], key['id']]
        rank(active, top_k=1)
        assert agent.recall(query='西风')[0] == [node['id']]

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

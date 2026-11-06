"""Contract §2 duplicate check, left to the Agent: the Graphiti title rule (character 3-gram Jaccard >= 0.9 on the fuzzy form, skipped
for a short single word, entropy below 1.5 and titles with no ASCII left) replaces the P5 any-word rule; near duplicates by meaning use
Duplicate threshold 0.57 (review), come back with reason and score, at most 5; allow_similar creates and still returns the meaning candidates.
Protocol simulation over the real /mcp route (FakeAI vectors, OpenAI shape)."""
from __future__ import annotations

from .conftest import BODY, MEMORY, OA_URL, OPENAI, QDRANT, Agent, candidates, connect, cosine, create, jaccard, listed, ok, settle, turn_on

PIN = 'Pin the uv Python version in CI pipelines'
NEAR = {'title': 'Embedding store mutex during an nginx rollout', 'approach': f'Take the mutex before uvicorn reloads the embedding store. {BODY}', 'scope': 'superme'}
FAR = {'title': 'Rotate the backup tapes every Friday', 'approach': f'Label each tape with the week number before storing it. {BODY}', 'scope': 'superme'}  # review: unrelated to both at the 0.57 default

def test_titles_sharing_only_common_words_are_new_and_a_nearly_identical_title_is_similar(start):
    with start() as active:
        pin = create(active, title=PIN, approach=f'uv python pin 3.12 in every job. {BODY}', scope='tooling')
        for title in ('Cache', 'ok ok ok', '向量库的文件锁'):
            create(active, title=title, approach=f'First note on {title}. {BODY}', scope='tooling')
        agent = Agent(active)
        remember = lambda title: agent.do('memory_remember', title=title, approach=f'Another note on {title}. {BODY}', scope='tooling')
        for title in ('Rotate the logs on a schedule', 'Python logging levels in CI'):  # P5 flagged any shared word, "the" included
            assert jaccard(PIN, title) < 0.2
            made = remember(title)
            assert made['status'] == 'created' and candidates(made) == []
        for title, first in (('cache!', 'Cache'), ('OK, ok, ok!', 'ok ok ok')):  # same fuzzy form, but one word under 6 characters / entropy 1.0
            assert jaccard(title, first) == 1.0 and remember(title)['status'] == 'created'
        assert remember('向量库的文件锁')['status'] == 'created'  # nothing is left of a Chinese title: only exact and meaning apply
        near = 'Pin the uv Python version in CI pipeline'
        assert jaccard(PIN, near) > 0.96
        similar = remember(near)
        assert similar['status'] == 'similar' and candidates(similar) == [(pin['id'], 'title')]
        assert abs(similar['similar'][0]['score'] - jaccard(PIN, near)) <= 0.01
        assert near not in [item['title'] for item in ok(active.get(MEMORY))['items']]  # not created

def test_a_near_duplicate_by_meaning_is_similar_with_its_score_and_allow_similar_creates_it_with_the_candidates(start):
    assert 0.57 < cosine(QDRANT, NEAR) < 0.85 and max(cosine(QDRANT, FAR), cosine(NEAR, FAR)) < 0.5  # NEAR is caught by the new default only
    with start() as active:
        target = create(active, **QDRANT)
        ranking = turn_on(active, 'semantic', (connect(active, 'openai', OA_URL, OPENAI), 'embeddings'))['ranking']
        assert (ranking['duplicate_threshold'], ranking['min_similarity']) == (0.57, 0.1)  # review: user chose the sourced 0.57 and Mem0's 0.1
        settle(active, semantic=1)
        agent = Agent(active)
        similar = agent.do('memory_remember', **NEAR)
        assert similar['status'] == 'similar' and candidates(similar) == [(target['id'], 'meaning')] and listed(active) == [target['id']]
        assert abs(similar['similar'][0]['score'] - cosine(QDRANT, NEAR)) <= 0.02
        made = agent.do('memory_remember', **NEAR, allow_similar=True)  # the Agent read the candidate and still wants a new entry
        assert made['status'] == 'created' and candidates(made) == [(target['id'], 'meaning')]
        far = agent.do('memory_remember', **FAR)
        assert far['status'] == 'created' and candidates(far) == []
        twins = {create(active, title=f'Holder rule {n}', approach=f'One process at a time opens the vector directory ({n}). {BODY}', scope='superme')['id']
                 for n in range(5)}
        settle(active, semantic=8)
        crowd = agent.do('memory_remember', title='Only one opener for the qdrant folder', approach=f'A second process waits for the lock. {BODY}', scope='superme')
        assert crowd['status'] == 'similar' and len(crowd['similar']) == 5  # the top 5 by cosine (0.99), not NEAR (0.81)
        assert {key for key, _ in candidates(crowd)} <= twins | {target['id']}

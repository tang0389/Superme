"""Filters come before the semantic limit, one refused text does not stop the others, and a broken index falls back to keywords."""
from __future__ import annotations

import pytest

from superme.core.errors import HubError
from superme.core.memory_retrieval import read_vectors

from .conftest import OA_URL, OPENAI, PARAPHRASE, Agent, connect, create, listed, patch, settle, turn_on

CLOSE = {'title': 'vector locks', 'scope': 'bulk'}  # nearer to PARAPHRASE than FAR
FAR = {'title': 'embeddings', 'approach': 'embeddings only', 'scope': 'rare', 'tags': ['odd']}


def on(active):
    turn_on(active, 'semantic', (connect(active, 'openai', OA_URL, OPENAI), 'embeddings'))
    return Agent(active)


def test_nearer_entries_outside_the_filter_do_not_push_a_match_out(start):
    with start() as active:
        for n in range(60):
            create(active, approach=f'embeddings under a mutex {n}', **CLOSE)
        target = create(active, **FAR)
        agent = on(active)
        settle(active, semantic=61)
        assert agent.recall(query=PARAPHRASE, limit=20)[0].count(target['id']) == 0  # without a filter the others are nearer
        for flt in ({'scope': 'rare'}, {'tags': ['odd']}):
            assert agent.recall(query=PARAPHRASE, **flt) == ([target['id']], True)


def test_a_refused_text_fails_alone_and_is_tried_again_at_the_next_start(start, fake):
    with start() as active:
        fake.refuse = 'POISON'
        for n in range(5):
            create(active, title=f'Note {n}', approach=f'text {n}')
        create(active, title='POISON', approach='refused')
        hidden = create(active, title='Hidden', approach='never sent anywhere')
        patch(active, hidden, suppressed=True)
        on(active)
        value = settle(active, semantic=6)['semantic']
        assert (value['indexed'], value['failed'], value['pending']) == (5, 1, 0)
        assert not any('never sent anywhere' in str(body) for body in fake.bodies('/embeddings'))
        fake.refuse = None
    with start() as active:
        assert settle(active, semantic=6)['semantic']['indexed'] == 6


def test_a_broken_index_falls_back_to_keywords_and_saving_still_works(start, monkeypatch):
    with start() as active:
        item = create(active, **FAR)
        agent = on(active)
        settle(active, semantic=1)
        def broken(*args, **kwargs):
            raise RuntimeError('damaged')
        monkeypatch.setattr(type(active.app.state.retrieval), '_collection', broken)
        assert agent.recall(query='embeddings') == ([item['id']], False)
        saved = agent.do('memory_remember', title='A new note', approach='kept', scope='rare')
        assert saved['status'] == 'created' and len(listed(active)) == 2


@pytest.mark.parametrize('value', [float('nan'), float('inf')])
def test_vectors_with_no_number_are_refused(value):
    with pytest.raises(HubError):
        read_vectors({'data': [{'embedding': [0.1, value]}]}, 1)


def test_a_recall_that_is_too_long_says_so(start):
    with start() as active:
        Agent(active).refused('memory_recall', 'query and scope up to 200 characters', query='x' * 201)

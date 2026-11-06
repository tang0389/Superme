"""P12 review regressions (supervisor): one test per accepted finding."""
from __future__ import annotations

from .conftest import BODY, OA_URL, OPENAI, Agent, candidates, connect, create, entities, get, lanes, settle, turn_on


def test_mixed_chinese_and_ascii_names_are_not_fuzzy_matched(start, fake):
    """§2 / §3 with §7: Graphiti's fuzzy form keeps only ASCII, so names with Chinese letters are matched exactly only."""
    fake.extract.update({'mixone': {'entities': [{'name': 'Qdrant 本地模式', 'type': 'concept'}]},
                         'mixtwo': {'entities': [{'name': 'Qdrant', 'type': 'library'}]}})
    with start() as active:
        first = create(active, title='SQLite 恢复数据库文件时要移走热日志', approach=f'mixone Qdrant 本地模式 note. {BODY}', scope='sqlite')
        result = Agent(active).do('memory_remember', title='SQLite 全文索引触发器只在索引列更新时触发',
                                  approach=f'mixtwo Qdrant library note. {BODY}', scope='sqlite')
        assert result['status'] == 'created' and candidates(result) == []  # was 'similar' with score 1.0 on 'sqlite'
        turn_on(active, 'graph', (connect(active, 'openai', OA_URL, OPENAI), 'chat'))
        settle(active, graph=2)
        one, two = entities(get(active, first)), entities(get(active, result['entry']['id']))
        assert set(one) == {'Qdrant 本地模式'} and set(two) == {'Qdrant'} and one['Qdrant 本地模式']['id'] != two['Qdrant']['id']


def test_a_typed_name_made_of_stop_words_is_kept_and_an_alias_never_takes_over_a_name(start, fake):
    """§3 (review, user 2026-11-06): Go typed as a language is kept; another entity's alias 'Python' does not seed queries for it."""
    fake.extract.update({'goone': {'entities': [{'name': 'Go', 'type': 'language'}, {'name': 'uv', 'type': 'tool', 'aliases': ['Python']}]},
                         'gotwo': {'entities': [{'name': 'Python', 'type': 'language'}]}})
    with start() as active:
        second = create(active, title='gotwo Python imports the working directory first', approach=f'Python sys.path detail. {BODY}', scope='python')
        first = create(active, title='goone uv pins the Go toolchain too', approach=f'Python wrappers call Go and uv. {BODY}', scope='python')
        # the newest entry is extracted first, so the alias holder 'uv' is stored before the entity named Python
        turn_on(active, 'graph', (connect(active, 'openai', OA_URL, OPENAI), 'chat'))
        settle(active, graph=2)
        assert {'Go', 'uv'} <= set(entities(get(active, first)))
        graph_hits = [key for key, found in lanes(active, 'what does Python import').items() if 'graph' in found]
        assert second['id'] in graph_hits  # the entity named Python, not the one with Python as an alias, starts the search


def test_a_bare_string_among_extracted_entities_does_not_lose_the_others(start, fake):
    """§3 (round 2): an extraction listing a plain string next to entity objects keeps the valid entities (a P12 regression)."""
    fake.extract.update({'bareone': '{"entities": ["Qdrant", {"name": "uv", "type": "tool"}], "relationships": []}'})
    with start() as active:
        made = create(active, title='bareone uv pins the interpreter', approach=f'uv python pin 3.12 next to Qdrant. {BODY}', scope='python')
        turn_on(active, 'graph', (connect(active, 'openai', OA_URL, OPENAI), 'chat'))
        value = settle(active, graph=1)['graph']
        assert (value['indexed'], value['failed']) == (1, 0) and set(entities(get(active, made))) == {'uv'}

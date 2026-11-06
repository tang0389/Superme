"""Contract §3 knowledge-graph layer and §4 graph route: extraction through a generation endpoint (Cloudflare and OpenAI shapes, first
JSON object of the reply, response_format dropped), unknown relationship types become related_to and dangling ones are dropped;
entities bring entries in over one and two hops (Max depth); aliases merge into the existing entity (NFKC, case) and match questions;
Extract query keywords finds a reworded question; bad JSON is Failed after 3 tries until Reindex; off then on does not extract again;
the user's delete takes the entry's graph data. Protocol simulation (FakeAI)."""
from __future__ import annotations

import json

from .conftest import BODY, CF_URL, CLOUDFLARE, MEMORY, OA_URL, OPENAI, Agent, connect, create, entities, get, ok, rank, reindex, retrieval, settle, turn_off, turn_on

def entity(name, kind, *aliases):
    return {'name': name, 'type': kind, 'aliases': list(aliases)}

def link(source, kind, target):
    return {'source': source, 'type': kind, 'target': target}

HOPS = {  # marker -> (entry, extraction); a chain Zephyrine - Quokkalib - Marblestack - Fennelworks
    'kgone': ({'title': 'kgone Zephyrine formats notebooks', 'approach': f'Zephyrine calls Quokkalib to parse cells. {BODY}', 'scope': 'graph'},
              {'entities': [entity('Zephyrine', 'tool', 'zephyr-fmt'), entity('Quokkalib', 'library')],
               'relationships': [link('Zephyrine', 'powered_by', 'Quokkalib'), link('Zephyrine', 'uses', 'Ghostlib')]}),
    'kgtwo': ({'title': 'kgtwo Quokkalib pins Marblestack', 'approach': f'Quokkalib breaks unless Marblestack stays on 2.x. {BODY}', 'scope': 'graph'},
              {'entities': [entity('Quokkalib', 'library'), entity('Marblestack', 'library')], 'relationships': [link('Quokkalib', 'depends_on', 'Marblestack')]}),
    'kgthree': ({'title': 'kgthree Marblestack ships inside Fennelworks', 'approach': f'Upgrade both together. {BODY}', 'scope': 'graph'},
                {'entities': [entity('Marblestack', 'library'), entity('Fennelworks', 'project')], 'relationships': [link('Marblestack', 'part_of', 'Fennelworks')]}),
    'kgfour': ({'title': 'kgfour Fennelworks release checklist', 'approach': f'Tag, build, sign. {BODY}', 'scope': 'graph'},
               {'entities': [entity('Fennelworks', 'project')], 'relationships': []}),
}

def test_entities_bring_entries_in_over_one_and_two_hops(start, fake):
    fake.extract.update({marker: extraction for marker, (_, extraction) in HOPS.items()})
    with start() as active:
        made = {marker: create(active, **fields)['id'] for marker, (fields, _) in HOPS.items()}
        agent = Agent(active)
        assert agent.recall(query='Zephyrine')[0] == [made['kgone']]  # keyword search alone
        cf = connect(active, 'cloudflare', CF_URL, CLOUDFLARE)
        seen = len(fake.requests)
        turn_on(active, 'graph', (cf, 'llama'))
        value = settle(active, graph=4)
        assert (value['graph']['indexed'], value['graph']['failed'], value['graph']['entities'], value['graph']['relationships']) == (4, 0, 4, 3)
        asked = fake.bodies('llama-3.1-8b-instruct', seen)
        assert all('response_format' not in body and body['max_tokens'] == 512 and isinstance(body['messages'], list) for body in asked)
        assert all(any(marker in json.dumps(body, ensure_ascii=False) for body in asked) for marker in HOPS)  # one extraction per entry
        one = get(active, made['kgone'])
        assert one['relationships'] == [link('Zephyrine', 'related_to', 'Quokkalib')]  # unknown type -> related_to; Ghostlib dropped
        assert {name: (item['type'], item['aliases']) for name, item in entities(one).items()} == {'Zephyrine': ('tool', ['zephyr-fmt']), 'Quokkalib': ('library', [])}
        full = agent.do('memory_recall', id=made['kgtwo'])
        assert set(entities(full)) == {'Quokkalib', 'Marblestack'} and full['relationships'] == [link('Quokkalib', 'depends_on', 'Marblestack')]
        assert set(agent.recall(query='Zephyrine')[0]) == {made['kgone'], made['kgtwo'], made['kgthree']}  # Max depth 2
        rank(active, max_depth=1)
        assert set(agent.recall(query='Zephyrine')[0]) == {made['kgone'], made['kgtwo']}
        rank(active, max_depth=2)
        assert active.delete(f"{MEMORY}/{made['kgthree']}", params={'expected_version': 1}).status_code == 204
        assert retrieval(active)['graph']['relationships'] == 2  # the user's delete takes the entry's graph data
        assert set(agent.recall(query='Zephyrine')[0]) == {made['kgone'], made['kgtwo']}

ALIASES = {
    'aliasone': ({'title': 'aliasone Quillmesh local mode needs close', 'approach': f'Call close() before reopening the directory. {BODY}', 'scope': 'graph'},
                 {'entities': [entity('Quillmesh', 'library', 'quillmesh-py')], 'relationships': []}),
    'aliastwo': ({'title': 'aliastwo Snapshots with quillmesh-py', 'approach': f'create_snapshot, then copy the file. {BODY}', 'scope': 'graph'},
                 {'entities': [entity('Quillmesh', 'library', 'QUILLMESH-PY', '羽网库')], 'relationships': []}),  # P12: the model reuses the offered name; aliases no longer merge
    'aliasthree': ({'title': 'aliasthree Payload indexes speed up Quillmesh filters', 'approach': f'Index the scope field. {BODY}', 'scope': 'graph'},  # P12: names must occur in the text
                   {'entities': [entity('Ｑｕｉｌｌｍｅｓｈ', 'library')], 'relationships': []}),  # full width: the same name after NFKC
}

def test_aliases_merge_into_one_entity_and_questions_find_it_by_alias_or_rewording(start, fake):
    fake.extract.update({marker: extraction for marker, (_, extraction) in ALIASES.items()})
    fake.extract['Berlin mesh engine'] = {'entities': ['Quillmesh']}  # query keywords: names only (the contract leaves the shape open)
    with start() as active:
        oa = connect(active, 'openai', OA_URL, OPENAI)
        turn_on(active, 'graph', (oa, 'chat'))
        made = {}
        for count, (marker, (fields, _)) in enumerate(ALIASES.items(), 1):  # one at a time, so the order of extraction is known
            made[marker] = create(active, **fields)['id']
            settle(active, graph=count)
        [second] = [text for text in fake.prompts('/chat/completions') if 'aliastwo' in text]
        assert 'Quillmesh' in second  # the existing entity whose alias the entry contains is offered to the model
        value = retrieval(active)['graph']
        assert (value['entities'], value['failed']) == (1, 0)
        found = [entities(get(active, made[marker])) for marker in ALIASES]
        assert all(list(item) == ['Quillmesh'] for item in found) and len({item['Quillmesh']['id'] for item in found}) == 1
        assert {'quillmesh-py', '羽网库'} <= set(found[0]['Quillmesh']['aliases']) and len(found[0]['Quillmesh']['aliases']) <= 5
        agent = Agent(active)
        assert set(agent.recall(query='羽网库')[0]) == set(made.values())  # an alias no entry text contains
        assert set(agent.recall(query='how to back up quillmesh-py safely')[0]) == set(made.values())
        assert agent.recall(query='tips for the Berlin mesh engine')[0] == []  # no name or alias in the question
        assert turn_on(active, 'graph', (oa, 'chat'), query_keywords=True)['graph']['query_keywords'] is True
        settle(active, graph=3)
        assert set(agent.recall(query='tips for the Berlin mesh engine')[0]) == set(made.values())  # the model names the entity

def test_bad_json_is_failed_until_reindex_and_off_then_on_does_not_extract_again(start, fake):
    fake.extract.update({'kgfive': {'entities': [entity('Zephyrine', 'tool', 'zephyr-fmt')], 'relationships': []},
                         'kgsix': 'I could not find anything to extract here.'})
    with start() as active:
        good = create(active, title='kgfive Zephyrine needs a config file', approach=f'Write zephyrine.toml first. {BODY}', scope='graph')
        bad = create(active, title='kgsix Notes without structure', approach=f'Loose thoughts on Marblestack. {BODY}', scope='graph')  # P12: names must occur in the text
        cf = connect(active, 'cloudflare', CF_URL, CLOUDFLARE)
        turn_on(active, 'graph', (cf, 'llama'))
        value = settle(active, graph=2)['graph']
        assert (value['indexed'], value['failed']) == (1, 1) and BODY not in str(value['last_error'])  # a later success may clear last_error
        assert sum('kgsix' in text for text in fake.prompts('llama-3.1-8b-instruct')) == 3  # Failed after 3 tries in a row
        assert get(active, bad)['entities'] == [] and list(entities(get(active, good))) == ['Zephyrine']
        fake.extract['kgsix'] = {'entities': [entity('Marblestack', 'library')], 'relationships': []}
        seen = len(fake.requests)
        ok(reindex(active, 'graph'))
        value = settle(active, graph=2)['graph']
        assert (value['indexed'], value['failed'], value['entities']) == (2, 0, 2)
        assert any('kgfive' in text for text in fake.prompts('llama-3.1-8b-instruct', seen))  # Reindex sends every entry again
        agent = Agent(active)
        assert agent.recall(query='zephyr-fmt')[0] == [good['id']]  # the alias, through the graph only
        turn_off(active, 'graph')
        assert agent.recall(query='zephyr-fmt')[0] == [] and retrieval(active)['graph']['entities'] == 2  # off keeps the data
        seen = len(fake.requests)
        turn_on(active, 'graph', (cf, 'llama'))
        assert agent.recall(query='zephyr-fmt')[0] == [good['id']]  # usable at once
        settle(active, graph=2)
        assert not any('kgfive' in text or 'kgsix' in text for text in fake.prompts('llama-3.1-8b-instruct', seen))  # not extracted again

"""Contract §3 graph denoising: an entity is kept only when its name or an alias appears in the entry text as a word sequence; names and
aliases made only of spaCy stop words / GraphRAG fillers, or a number under 3 digits, are dropped and never start the graph lane; merging
is by normalized name, then the Graphiti fuzzy rule, never by alias; only entities named in the text (plus neighbours at cosine >= 0.6)
are offered to the model. Protocol simulation (FakeAI, OpenAI shapes), both layers on."""
from __future__ import annotations

from contextlib import closing
import json
import sqlite3

from .conftest import BODY, both_layers, create, entities, get, inside, lanes, retrieval, settle, turn_on

def entity(name, kind, *aliases):
    return {'name': name, 'type': kind, 'aliases': list(aliases)}

def link(source, kind, target):
    return {'source': source, 'type': kind, 'target': target}

NOISE = {  # marker -> (entry, extraction reply)
    'noiseone': ({'title': 'noiseone Marblestack Engine pins Quokkalib', 'approach': f'Marblestack Engine breaks unless Quokkalib stays on 2.x. {BODY}', 'scope': 'graph'},
                 {'entities': [entity('Marblestack Engine', 'library'), entity('Quokkalib', 'library')],
                  'relationships': [link('Marblestack Engine', 'depends_on', 'Quokkalib')]}),
    'noisetwo': ({'title': 'noisetwo Zephyrine formats notebooks', 'scope': 'graph',
                  'approach': f'Zephyrine needs none of the things it used to: set the stuff once, something like 40 cells, then run jupytext. {BODY}'},
                 {'entities': [entity('Zephyrine', 'tool', 'Marblestack Engine', 'none', '40', 'zephyr-fmt'), entity('Jupytext Sync', 'tool', 'jupytext'),
                               entity('Ghostframe', 'tool'), entity('Zeph', 'tool'), entity('the', 'concept'), entity('stuff', 'concept'),
                               entity('things', 'concept'), entity('something', 'concept'), entity('none of the things', 'concept'), entity('40', 'data')],
                  'relationships': [link('Zephyrine', 'uses', 'Ghostframe'), link('Zephyrine', 'uses', 'Jupytext Sync')]}),
    'noisethree': ({'title': 'noisethree Marblestack Engines and QUOKKALIB upgrade together', 'approach': f'Upgrade Marblestack Engines with QUOKKALIB. {BODY}', 'scope': 'graph'},
                   {'entities': [entity('Marblestack Engines', 'library'), entity('QUOKKALIB', 'library')], 'relationships': []}),
}

def noisy(active, fake):
    """Both layers on, then the entries one at a time so each extraction sees the ones before; -> (resource id, {marker: id})."""
    fake.extract.update({marker: reply for marker, (_, reply) in NOISE.items()})
    oa, made = both_layers(active), {}
    for count, (marker, (fields, _)) in enumerate(NOISE.items(), 1):
        made[marker] = create(active, **fields)['id']
        settle(active, semantic=count, graph=count)
    return oa, made

def test_entities_missing_from_the_text_or_generic_are_dropped_and_aliases_no_longer_merge(start, fake):
    with start() as active:
        _, made = noisy(active, fake)
        one, two, three = (get(active, made[marker]) for marker in NOISE)
        kept = entities(two)
        assert set(kept) == {'Zephyrine', 'Jupytext Sync'}  # Ghostframe / Zeph are not in the text as words; the rest are generic
        assert not {'none', '40'} & {alias.lower() for alias in kept['Zephyrine']['aliases']}
        assert two['relationships'] == [link('Zephyrine', 'uses', 'Jupytext Sync')]  # the one to Ghostframe went with it
        assert kept['Zephyrine']['id'] not in {item['id'] for item in one['entities']}  # alias "Marblestack Engine" is no merge key
        assert {item['id'] for item in three['entities']} == {item['id'] for item in one['entities']}  # by name; Engines by Jaccard 0.94
        assert retrieval(active)['graph']['entities'] == 4
        asked = {marker: [text for text in fake.prompts('/chat/completions') if marker in text] for marker in NOISE}
        [second], [third] = asked['noisetwo'], asked['noisethree']
        assert 'Marblestack' not in second and 'Quokkalib' not in second  # neither in its text nor a neighbour at cosine >= 0.6
        assert 'Quokkalib' in third  # its text names QUOKKALIB: the existing entity is offered

def test_generic_words_never_start_the_graph_lane_even_from_data_extracted_before(start, fake, data_dir):
    fake.extract['something about the stuff'] = {'entities': ['stuff', 'something', 'none']}  # query keywords: generic names only
    with start() as active:
        oa, made = noisy(active, fake)
    with closing(sqlite3.connect(inside(data_dir / 'state/superme.sqlite'))) as db, db:  # P11 rules kept such aliases; no re-extraction (§3)
        db.execute("UPDATE memory_entities SET aliases = ? WHERE name = 'Zephyrine'", (json.dumps(['zephyr-fmt', 'none', '40', 'stuff']),))
    with start() as active:
        assert 'graph' in lanes(active, 'Zephyrine')[made['noisetwo']]  # the entity itself does
        for question in ('none', '40', 'none of the things'):
            assert not any('graph' in found for found in lanes(active, question).values()), question
        turn_on(active, 'graph', (oa, 'chat'), query_keywords=True)
        settle(active, semantic=3, graph=3)
        seen = len(fake.requests)
        found = lanes(active, 'something about the stuff')
        assert any('something about the stuff' in text for text in fake.prompts('/chat/completions', seen))  # the model was asked
        assert not any('graph' in lane for lane in found.values())

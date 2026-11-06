"""P12 fixtures: the P11 fixtures re-exported (in-process create_app(..., require_token=False), MemoryKeyring, httpx2 MockTransport
answered by FakeAI, a protocol simulation of the Cloudflare / OpenAI shapes: never a real provider, the network or the Keychain), plus
`heads` (recall headers with the §4 `matched` field), `lanes` (the same seen through explain), `candidates` (§2 reason / score) and
the §2 title and meaning measures, used only to pick fixture texts on a known side of each threshold."""
from __future__ import annotations

import json
import math
import re

from p11.conftest import (BODY, HEADER, MEMORY, OA_URL, OPENAI, PARAPHRASE, QDRANT, Agent, connect, create, data_dir, entities,  # noqa: F401
                          explain, fake, get, inside, listed, ok, patch, retrieval, sandbox, settle, start, turn_on, vector)

LANES = ('keyword', 'semantic', 'graph')

def heads(agent, **arguments):
    """memory_recall -> {id: matched}; every header is the P11 header plus `matched` (§4) and carries no body text."""
    value = agent.do('memory_recall', **arguments)
    for head in value['entries']:
        assert set(head) == HEADER | {'matched'} and BODY not in json.dumps(head, ensure_ascii=False), head
    return {head['id']: head['matched'] for head in value['entries']}

def lanes(active, question):
    """POST .../retrieval/explain -> {id: the lanes that ranked it, in keyword / semantic / graph order}."""
    return {key: [lane for lane in LANES if item[lane] is not None] for key, item in explain(active, query=question)[3].items()}

def candidates(result):
    """-> [(id, reason)] of a remember result's `similar`; each reason is title / meaning and each score has two decimals (§2)."""
    items = result.get('similar') or []
    assert all(item['reason'] in ('title', 'meaning') and item['score'] == round(item['score'], 2) for item in items), items
    return [(item['id'], item['reason']) for item in items]

def jaccard(one, two):
    """§2 (Graphiti): lowercase, keep [a-z0-9' ], collapse spaces, drop spaces, character 3-gram sets, Jaccard."""
    def grams(title):
        text = ''.join(re.sub(r"[^a-z0-9' ]", ' ', title.lower()).split())
        return {text[index:index + 3] for index in range(len(text) - 2)}
    first, second = grams(one), grams(two)
    return len(first & second) / len(first | second)

def cosine(one, two, size=256):
    """FakeAI cosine of two entries' vector text (title, scope, approach, outcome, tags; P11 §3)."""
    text = lambda item: '\n'.join([item['title'], item['scope'], item['approach'], item.get('outcome', ''), ' '.join(item.get('tags', []))])
    first, second = vector(text(one), size), vector(text(two), size)
    return sum(a * b for a, b in zip(first, second)) / math.sqrt(sum(a * a for a in first) * sum(b * b for b in second))

def both_layers(active):
    """Semantic search (OpenAI embeddings) and Knowledge graph (OpenAI chat) on one tested connection; -> its resource id."""
    oa = connect(active, 'openai', OA_URL, OPENAI)
    turn_on(active, 'semantic', (oa, 'embeddings'))
    turn_on(active, 'graph', (oa, 'chat'))
    return oa

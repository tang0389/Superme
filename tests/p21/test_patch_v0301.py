"""v0.30.1 (supervisor, user 2026-11-18): an evaluation's ranking groups results by metric and unit, so a fraction and a percentage of the
same metric never rank together; a percentage may be written for a fraction the quote states (0.85 -> 85 %), nothing else is converted; a resource's official icon is served from the image cache, only for the user's own resources, and Clear
cache (Cached images) removes it. In-process app, self-made Library in tmp_path; no network (the cached copy is written first)."""
from __future__ import annotations

import hashlib

from .conftest import AIME, Q


def test_ranking_keeps_units_apart(g):
    dapo, grpo = g.node('technique', 'DAPO'), g.node('technique', 'GRPO')
    aime = g.record('evaluation', 'benchmark', 'AIME 2024', dapo, 'evaluated_on')
    g.result(dapo, aime, 'avg@32', 50.0, unit='%', evidence=AIME)
    g.result(grpo, aime, 'avg@32', 30.0, evidence=AIME)
    comparison = g.read(record=aime)['comparison']
    assert sorted((group['metric'], group['unit'] or '', [row['value'] for row in group['results']]) for group in comparison) == \
        [('avg@32', '', [30.0]), ('avg@32', '%', [50.0])]


def test_icons_come_from_the_cache_and_clear_cache_removes_them(client, data_dir):
    made = client.post('/api/v1/api/connections', json={'name': 'Example', 'base_url': 'https://api.example.com/v1', 'auth': {'type': 'none'}, 'endpoints': []})
    assert made.status_code == 201, made.text
    src = 'https://example.com/favicon.ico'
    image = b'\x89PNG\r\n\x1a\n' + b'\x00' * 32
    cache = data_dir / 'image-cache'
    cache.mkdir(parents=True, exist_ok=True)
    (cache / hashlib.sha256(src.encode()).hexdigest()).write_bytes(image)
    shown = client.get('/api/v1/icons', params={'src': src})
    assert (shown.status_code, shown.headers['content-type'], shown.content) == (200, 'image/png', image)
    assert client.get('/api/v1/icons', params={'src': 'https://elsewhere.example.org/logo.png'}).status_code == 404
    sizes = client.post('/api/v1/storage/clear', json={'keys': ['cached_images']}).json()['items']
    assert {item['key']: item['size'] for item in sizes}['cached_images'] == 0 and not any(cache.glob('*'))


def test_a_percentage_may_stand_for_the_quoted_fraction(g):
    t = g.node('technique', 'DAPO')
    aime = g.record('evaluation', 'benchmark', 'AIME 2024', t, 'evaluated_on')
    result = dict(technique=t, evaluation=aime, metric='precision', evidence=Q('Calibration', 'keeps a precision of .85 on held-out problems'))
    assert 'not in the quote' in g.refused('result', value=85, **result) and 'not in the quote' in g.refused('result', value=8.5, unit='%', **result)
    assert g.write('result', value=85, unit='%', **result)['status'] == 'created'

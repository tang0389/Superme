"""P21 fixtures: P19's in-process app (create_app(..., require_token=False, enable_new_clients=True), MemoryKeyring, TestClient), its
self-made Library and Graph helper on the real /mcp route, plus P21's own files in that Library: rl/results.md (one section per number
case), rl/sweep.md (55 numbers), private/scores.md (to hide) and papers/table.pdf (a table whose cells are set apart with Td, as typeset
tables are; pypdf reads each row as one line). Response shapes the contract leaves open live in the accessors below. Every path stays in
the runner's basetemp."""
from __future__ import annotations

from pathlib import Path

import pytest

from p11.conftest import restore  # noqa: F401
from p18.conftest import opened  # noqa: F401
from p19.conftest import (FOLDERS, GRAPH, Graph, client, data_dir, error, folders, hide, http_log, inside, items, lib, ok, quoted, sandbox,  # noqa: F401
                          strings, where)
from p19.test_evidence import QUOTE_REFUSED  # noqa: F401

SEEDS = 'Accuracy per seed: ' + ' '.join(f'{n}.5' for n in range(1, 56)) + ' points.'
SECTIONS = {'AIME': 'On AIME 2024 DAPO reaches 50.0 avg@32 and GRPO reaches 30.0 avg@32 after training.',
            'Lengths': 'Mean response length after training: GRPO 2,100, DAPO 1,250 tokens per answer.',
            'Calibration': 'The verifier keeps a precision of .85 on held-out problems.',
            'Throughput': 'The rollout engine processes 1,234.5 samples per second on eight GPUs.',
            'Steps': 'DAPO matches the baseline within 150 steps of training on the full set.',
            'Ablation': 'Removing Clip-Higher changes accuracy by -2.5 points against the full recipe.',
            'Gain': 'Dynamic sampling raises accuracy by 4.5 points over plain GRPO training.',
            'Signs': 'Overlong shaping moves accuracy by \u22121.5 points and token-level loss by \u20130.8 points.',
            'Share': 'DAPO solves 50% of the held-out problems in the final evaluation.',
            'Glued': 'Ablation without Clip-Higher\u22122.5 points on AIME 2024.'}  # supervisor (review 3)
RESULTS_MD = '# Results\n\n' + ''.join(f'## {anchor}\n{text}\n\n' for anchor, text in SECTIONS.items())
TABLE = [[(0, 'Table 2: Accuracy on AIME by method.')], [(0, 'Method'), (120, 'AIME 2024'), (220, 'AIME 2025')],
         [(0, 'GRPO'), (120, '30.0'), (220, '21.4')], [(0, 'DAPO'), (120, '50.0'), (220, '32.5')]]

def Q(anchor, quote):
    return quoted('Wiki', 'rl/results.md', quote, anchor=anchor)

AIME = Q('AIME', 'On AIME 2024 DAPO reaches 50.0 avg@32 and GRPO reaches 30.0 avg@32')
LENGTHS = Q('Lengths', 'GRPO 2,100, DAPO 1,250 tokens per answer')
SWEEP = quoted('Wiki', 'rl/sweep.md', SEEDS, anchor='Seeds')
ROW = quoted('Wiki', 'papers/table.pdf', 'DAPO 50.0 32.5', pages='1')
PRIVATE = quoted('Wiki', 'private/scores.md', 'Our private rerun puts DAPO at 47.5 avg@32 on AIME 2024', anchor='Rerun')

def table_pdf(path, rows):
    lines = [f'1 0 0 1 72 {720 - 14 * n} Tm ' + ' '.join(f'{x - before} 0 Td ({text}) Tj' for (x, text), before in zip(row, [0, *(x for x, _ in row)]))
             for n, row in enumerate(rows)]
    stream = ' '.join(['BT /F1 10 Tf', *lines, 'ET']).encode()
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [4 0 R] /Count 1 >>', b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
               b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents 5 0 R >>',
               b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream']
    out, offsets = bytearray(b'%PDF-1.4\n'), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f'{number} 0 obj\n'.encode() + body + b'\nendobj\n'
    xref = len(out)
    out += b'xref\n0 6\n0000000000 65535 f \n' + ''.join(f'{o:010d} 00000 n \n' for o in offsets).encode()
    Path(path).write_bytes(bytes(out + f'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()))

class G(Graph):
    """P19's Graph with §2 records and §4 results; `record` and `result` create and return the new id."""
    def made(self, op, **fields):
        if op not in ('record', 'result'):
            return super().made(op, **fields)
        value = self.write(op, **fields)
        assert value['status'] == 'created', value
        return value[op]['id']

    def record(self, type, kind, name, node, role, evidence=AIME, **fields):
        return self.made('record', type=type, kind=kind, name=name, node=node, role=role, evidence=evidence, **fields)

    def result(self, technique, evaluation, metric, value, evidence=AIME, **fields):
        return self.made('result', technique=technique, evaluation=evaluation, metric=metric, value=value, evidence=evidence, **fields)

def files(lib):
    (lib / 'Wiki/rl/results.md').write_text(RESULTS_MD)
    (lib / 'Wiki/rl/sweep.md').write_text(f'# Sweep\n\n## Seeds\n{SEEDS}\n')
    (lib / 'Wiki/private/scores.md').write_text('# Scores\n\n## Rerun\nOur private rerun puts DAPO at 47.5 avg@32 on AIME 2024.\n')
    table_pdf(lib / 'Wiki/papers/table.pdf', TABLE)

@pytest.fixture
def g(client, folders, lib):
    files(lib)
    return G(client)

ident = lambda value: value['id'] if isinstance(value, dict) else value  # noqa: E731
ids = lambda value: [ident(x) for x in items(value)]  # noqa: E731

def ids_in(value):
    """Every `id` inside a list or tree of headers (lineage may come flat or nested)."""
    if isinstance(value, list):
        return set().union(set(), *map(ids_in, value))
    if isinstance(value, dict):
        return ({value['id']} if isinstance(value.get('id'), str) else set()) | ids_in([v for v in value.values() if isinstance(v, (list, dict))])
    return set()

def recs(page):  # §6 a node page's records: (record id, role, kind) per attachment
    return sorted((x['record']['id'], x['role'], x['record']['kind']) for x in items(page['records']))

def results(page):  # §6 a technique page's results: {result id: row}
    return {x['id']: x for x in items(page['results'])}

def groups(page):  # §6 a record page's comparison: {metric: group}
    return {group['metric']: group for group in page['comparison']}  # adapted: the comparison is `comparison`, rows in `results`

def ranking(page):
    return {metric: [(ident(row['technique']), row['value']) for row in group['results']] for metric, group in groups(page).items()}  # adapted: rows in `results`

def attached(page):  # §6 the nodes a record is attached to: (node id, role)
    return sorted((ident(x['node']), x['role']) for x in items(page['attachments']))

def spawned(page):
    return {x['id']: x['count'] for x in items(page['derived']['spawned_directions'])}  # adapted: derived key `spawned_directions`

def setting(row):
    return {k: v for k, v in (row['setting'] or {}).items() if v is not None}

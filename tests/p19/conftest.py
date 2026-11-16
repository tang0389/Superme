"""P19 fixtures: the in-process app (create_app(..., require_token=False, enable_new_clients=True), project MemoryKeyring) over TestClient,
P11's Agent on the real /mcp route, and a self-made Library in tmp_path, never a user folder: Wiki (Markdown with heading anchors, a PDF
whose pypdf text loses the space before a bold run and breaks a hyphenated word over two lines, private/ to hide from Agents) and Shelf
(to be removed). Superme only reads the folders; every path stays in the runner's basetemp."""
from __future__ import annotations

import json
from pathlib import Path
import re

import pytest

from superme.core.credentials import MemoryKeyring

from p11.conftest import BASE, Agent, data_dir, error, inside, ok, restore, sandbox  # noqa: F401

GRAPH, FOLDERS = '/api/v1/library/graph', '/api/v1/library/folders'
KINDS = {'node': 'node', 'relation': 'relation', 'paper': 'paper', 'attach': 'attachment'}
DAPO_MD = '\n'.join(['# DAPO notes', '', '## Clip-Higher', 'DAPO raises the upper clip range so the policy does not collapse into',
                     'low entropy, which keeps exploration alive during long RL runs.', '', '## Token-level loss',
                     'The token-level policy gradient loss gives longer responses a', 'proportionate weight in each update.', ''])
PRIVATE_MD = '# Private\n\n## Entropy\nPolicy entropy drops sharply in the first hundred steps of GRPO training.\n'
SURVEY_MD = '# Survey\n\n## Variants\nMost GRPO variants change the clipping range and the loss normalisation.\n'
PDF_PAGES = [[[('F1', 'We propose the'), ('F2', 'Decoupled Clip and Dynamic sAmpling')],
              [('F2', 'Policy Optimization'), ('F1', ' (DAPO) algorithm, which reaches 50 points')],
              [('F1', 'on AIME 2024 with Qwen2.5-32B and beats DeepSeek-')],
              [('F1', 'R1-Zero-Qwen-32B with half of the training steps.')]],
             [[('F1', 'Clip-Higher raises the upper clipping range and keeps the')],
              [('F1', 'policy entropy from collapsing early in training.')]]]

def pdf(path, pages):
    """A hand-written PDF: per page, lines of (font, text) runs set with Tj one after another and T* between lines (F2 is bold)."""
    escape = lambda text: text.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')  # noqa: E731
    kids = ' '.join(f'{5 + 2 * i} 0 R' for i in range(len(pages)))
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', f'<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>'.encode(),
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>', b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>']
    for i, lines in enumerate(pages):
        ops = ['BT 14 TL 72 720 Td'] + [op for n, runs in enumerate(lines) for op in (['T*'] if n else []) + [f'/{f} 11 Tf ({escape(t)}) Tj' for f, t in runs]]
        stream = ' '.join(ops + ['ET']).encode()
        objects.append(f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> '
                       f'/Contents {6 + 2 * i} 0 R >>'.encode())
        objects.append(b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream')
    out, offsets = bytearray(b'%PDF-1.4\n'), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f'{number} 0 obj\n'.encode() + body + b'\nendobj\n'
    xref = len(out)
    out += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode() + b''.join(f'{o:010d} 00000 n \n'.encode() for o in offsets)
    out += f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()
    Path(path).write_bytes(bytes(out))

@pytest.fixture
def lib(tmp_path):
    root = inside(tmp_path) / 'fixture'
    for name in ('Wiki/rl', 'Wiki/papers', 'Wiki/private', 'Shelf'):
        (root / name).mkdir(parents=True)
    (root / 'Wiki/rl/dapo.md').write_text(DAPO_MD)
    (root / 'Wiki/rl/grpo.md').write_text('# GRPO\n\nGroup relative advantages replace the value model.\n')
    (root / 'Wiki/private/notes.md').write_text(PRIVATE_MD)
    pdf(root / 'Wiki/papers/dapo.pdf', PDF_PAGES)
    (root / 'Shelf/survey.md').write_text(SURVEY_MD)
    return root

@pytest.fixture
def client(data_dir):
    from fastapi.testclient import TestClient
    from superme.app import create_app
    app = create_app(data_dir=inside(data_dir), require_token=False, enable_new_clients=True, keyring=MemoryKeyring())
    with TestClient(app, base_url=BASE, raise_server_exceptions=False) as active:
        yield active

@pytest.fixture
def folders(client, lib):
    """Wiki and Shelf registered by the user; -> {name: Folder}."""
    return {name: ok(client.post(FOLDERS, json={'path': str(lib / name), 'name': name, 'description': f'{name} notes'}), 201) for name in ('Wiki', 'Shelf')}

def hide(client, folder, path, hidden=True):
    """P17: PUT .../hidden as the user (the eye in the Library reader)."""
    current = next(f for f in ok(client.get(FOLDERS))['items'] if f['id'] == folder['id'])
    return ok(client.put(f"{FOLDERS}/{folder['id']}/hidden", json={'expected_version': current['version'], 'path': path, 'hidden': hidden}))

def where(folder, path, **at):
    return {'folder': folder, 'path': path, **at}

def quoted(folder, path, quote, **at):
    return {'location': where(folder, path, **at), 'quote': quote}

def items(value):
    """A list in a result: `{items, more}` (Design) or a plain list."""
    return value['items'] if isinstance(value, dict) else value

def names(value):
    return sorted(item['name'] for item in items(value))

def strings(value):
    """Every string inside a JSON value (ids in a log record's cascade, wherever the record puts them)."""
    if isinstance(value, dict):
        return {s for v in value.values() for s in strings(v)}
    if isinstance(value, list):
        return {s for v in value for s in strings(v)}
    return {value} if isinstance(value, str) else set()

class Graph:
    """library_graph_read / library_graph_write for one MCP client (P11 Agent on POST /mcp; its clientInfo.name is the editor's name)."""
    def __init__(self, active, name='codex'):
        self.agent = Agent(active, name)
        self.cited = self.holder = None

    def held(self, op, fields):
        """P20c (user 2026-11-16): a new paper is written with the node it belongs to; the historical tests that are not about that
        attach their papers to one shared fixture technique."""
        if op != 'paper' or 'id' in fields or 'node' in fields:
            return fields
        if self.holder is None:
            failed, value = self.call('library_graph_write', {'op': 'node', 'type': 'technique', 'name': 'P20c fixture holder', 'allow_similar': True})
            assert not failed and value['status'] == 'created', value
            self.holder = value['node']['id']
        return {**fields, 'node': self.holder, 'role': 'applies'}

    def source(self):
        """P20b (user 2026-11-16): problems, findings and every relation but belongs_to need a source when written; the historical tests
        that are not about sources cite one shared fixture paper."""
        if self.cited is None:
            value = self.write('paper', title='P20b fixture source')
            self.cited = value['paper']['id'] if value['status'] == 'created' else value['similar'][0]['id']
        return {'paper': self.cited}

    def call(self, tool, arguments):
        """-> (is_error, structured result or error text); arguments go as one dict, since `name` is also a node field."""
        message = self.agent.request('tools/call', {'name': tool, 'arguments': arguments})
        if 'error' in message:
            return True, json.dumps(message['error'])
        result = message['result']
        text = ''.join(block.get('text', '') for block in result['content'] if block.get('type') == 'text')
        return (True, text) if result.get('isError') else (False, result.get('structuredContent') or json.loads(text))

    def write(self, op, **fields):
        failed, value = self.call('library_graph_write', {'op': op, **self.held(op, fields)})
        assert not failed and value['status'] in {'created', 'updated', 'deleted', 'exists', 'similar'}, value
        return value

    def refused(self, op, **fields):
        failed, text = self.call('library_graph_write', {'op': op, **self.held(op, fields)})
        assert failed, text
        return text.lower()

    def made(self, op, **fields):
        """A write that must create; -> the new item's id."""
        value = self.write(op, **fields)
        assert value['status'] == 'created', value
        made = value[KINDS[op]]
        return made if isinstance(made, str) else made['id']  # adapted: attach answers the attachment id itself

    def node(self, type, name, **fields):
        if type in ('problem', 'finding') and 'evidence' not in fields and 'id' not in fields:
            fields['evidence'] = self.source()  # P20b
        return self.made('node', type=type, name=name, **fields)

    def relate(self, source, type, target, **fields):
        if type != 'belongs_to' and 'evidence' not in fields:
            fields['evidence'] = self.source()  # P20b
        return self.made('relation', source=source, type=type, target=target, **fields)

    def read(self, **arguments):
        failed, value = self.call('library_graph_read', arguments)
        assert not failed, value
        return value

    def missing(self, **arguments):
        failed, text = self.call('library_graph_read', arguments)
        assert failed, text
        return text.lower()

    def log(self, **arguments):
        value = self.read(log=True, **arguments)
        assert set(value) == {'items', 'next'}, value
        return value

    def everything(self, **arguments):
        """The whole edit log, newest first, following `next`."""
        out, page = [], self.log(**arguments)
        while True:
            out += page['items']
            if page['next'] is None:
                return out
            page = self.log(before=page['next'], **arguments)

def http_log(client, **params):
    out, page = [], ok(client.get(f'{GRAPH}/log', params=params))
    while True:
        out += page['items']
        if page['next'] is None:
            return out
        page = ok(client.get(f'{GRAPH}/log', params={**params, 'before': page['next']}))

def folded(text):
    return re.sub(r'\s+', ' ', text).strip()

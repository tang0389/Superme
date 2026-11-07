"""P6 fixtures: create_app(..., require_token=False) over TestClient, a dense self-made library folder in tmp_path (never a user folder),
and the in-memory fastmcp gateway client. Every write stays in Superme; the library folder itself is only read."""
from __future__ import annotations

import json
import os
from pathlib import Path
from uuid import uuid4

import pytest

PROJECT = Path(__file__).resolve().parents[2].resolve()
TREE = Path(__file__).resolve().parents[2]
ROOT = '/api/v1/library'
BODY = 'BODY_SENTINEL_P6_c41d'      # only ever inside file contents
HIDDEN = 'HIDDEN_SENTINEL_P6_77ab'  # only inside hidden files
OUTSIDE = 'OUTSIDE_SENTINEL_P6_19ee'  # only in the folder next to the library
PNG = b'\x89PNG\r\n\x1a\n' + b'\x00\x00\x00\rIHDR' + bytes(range(64))
ALPHA = '\n'.join(['# Alpha', 'intro line', '## Setup', 'setup body', f'<a id="deep-link"></a>', 'anchored text', '<a name="other"></a>',
                   'other text', '## Usage notes', 'usage body', '## Final', 'final body']) + '\n'

def inside(path):
    path = Path(path).resolve()
    assert path.is_relative_to(PROJECT), 'All P6 artifacts must remain in Superme'
    return path

def pytest_configure(config):
    if config.option.basetemp is None:
        config.option.basetemp = str(TREE / 'tests/p6/.artifacts' / uuid4().hex)
    inside(config.option.basetemp)

def make_pdf(path, texts):
    """A minimal hand-written PDF: one Helvetica text content stream per page, exact xref offsets."""
    kids = ' '.join(f'{4 + 2 * i} 0 R' for i in range(len(texts)))
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', f'<< /Type /Pages /Kids [{kids}] /Count {len(texts)} >>'.encode(),
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    for i, text in enumerate(texts):
        stream = f'BT /F1 12 Tf 72 720 Td ({text}) Tj ET'.encode()
        objects.append(f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>'.encode())
        objects.append(b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream')
    out, offsets = bytearray(b'%PDF-1.4\n'), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f'{number} 0 obj\n'.encode() + body + b'\nendobj\n'
    xref = len(out)
    out += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode() + b''.join(f'{o:010d} 00000 n \n'.encode() for o in offsets)
    out += f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()
    Path(path).write_bytes(bytes(out))

def build(root: Path) -> Path:
    """Dense fixture tree; returns the library folder. A sibling 'outside' folder is the target of escaping symlinks."""
    lib, outside = root / 'lib', root / 'outside'
    for directory in (lib / 'notes/deep', lib / 'many', lib / 'zeta', lib / '.hidden', outside):
        directory.mkdir(parents=True)
    (outside / 'secret.txt').write_text(f'{OUTSIDE} plan\n')
    (lib / 'readme.MD').write_text('# Guide\nStart in notes/. ' + 'g' * 20000 + '\n')
    (lib / 'index.md').write_text('# Index\nsecond guide\n')
    (lib / 'notes/alpha.md').write_text(ALPHA)
    (lib / 'notes/deep/inner.txt').write_text(f'deep line {BODY}\n')
    (lib / 'notes/project plan.md').write_text(f'Kickoff Meeting moved to Friday {BODY}\nmeeting only\nkickoff only\n')
    (lib / 'notes/beta.txt').write_text(''.join(f'line {n:05d} {BODY} ' + 'x' * 40 + '\n' for n in range(1, 3001)))
    (lib / 'page.html').write_text(f'<html><head><style>.STYLE_SENTINEL_P6{{}}</style><script>var SCRIPT_SENTINEL_P6 = 1</script></head>'
                                   f'<body><p>Para one {BODY}</p><div>Para two kickoff meeting</div></body></html>')
    make_pdf(lib / 'doc.pdf', [f'PDFPAGE{n:02d} kickoff meeting' for n in range(1, 23)])
    (lib / 'broken.pdf').write_bytes(b'%PDF-1.4\nnot really a pdf\n')
    (lib / 'pic.png').write_bytes(PNG)
    with open(lib / 'huge.png', 'wb') as handle:
        handle.truncate(10 * 1024 * 1024 + 1)
    with open(lib / 'huge.txt', 'wb') as handle:
        handle.write(b'big text\n' * 1000)
        handle.truncate(16 * 1024 * 1024 + 1)
    (lib / 'blob.bin').write_bytes(b'\x00\x01\x02' * 100)
    (lib / 'zeta/z.md').write_text('z\n')
    for n in range(510):
        (lib / f'many/f{n:03d}.txt').write_text('m\n')
    (lib / '.hidden/secret.md').write_text(f'{HIDDEN} kickoff meeting\n')
    (lib / '.dot.md').write_text(f'{HIDDEN} kickoff meeting\n')
    (lib / 'notes/.private.txt').write_text(f'{HIDDEN} kickoff meeting\n')
    os.symlink(outside, lib / 'escape')
    os.symlink(outside / 'secret.txt', lib / 'notes/link.txt')
    return lib

def snapshot(root: Path):
    """Every entry under the folder with its bytes and mtime; symlinks are not followed."""
    out = {}
    for path in sorted(root.rglob('*')):
        stat = path.lstat()
        content = path.read_bytes() if path.is_file() and not path.is_symlink() and stat.st_size < 1_000_000 else stat.st_size
        out[str(path.relative_to(root))] = (content, stat.st_mtime_ns)
    return out

@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    inside(tmp_path)
    boundary = tmp_path / 'boundary'
    (boundary / 'temp').mkdir(parents=True)
    monkeypatch.setenv('SUPERME_WORKSPACE_ROOT', str(boundary))
    for key in ('TMPDIR', 'TMP', 'TEMP'):
        monkeypatch.setenv(key, str(boundary / 'temp'))
    return boundary

@pytest.fixture
def data_dir(sandbox):
    return sandbox / 'data'

@pytest.fixture
def client(data_dir):
    from fastapi.testclient import TestClient
    from superme.app import create_app
    with TestClient(create_app(data_dir=inside(data_dir), require_token=False, enable_new_clients=True), base_url='http://127.0.0.1:8766', raise_server_exceptions=False) as active:
        yield active

@pytest.fixture
def lib(tmp_path):
    return build(inside(tmp_path) / 'fixture')

@pytest.fixture
def folder(client, lib):
    response = client.post(f'{ROOT}/folders', json={'path': str(lib), 'name': 'Docs', 'description': 'Fixture library'})
    assert response.status_code == 201, response.text
    return response.json()

def agent(client):
    from fastmcp import Client
    from mcp.types import Implementation
    return Client(client.app.state.mcp, name='p6-probe', client_info=Implementation(name='p6-probe', version='9.9'))

async def call(gateway, name, **arguments):
    """Contract §6: structured_content is the object and content is its JSON text."""
    result = await gateway.call_tool(name, arguments)
    assert not result.is_error, result.content
    assert [block.type for block in result.content] == ['text'] and json.loads(result.content[0].text) == result.structured_content
    return result.structured_content

async def failed(gateway, name, **arguments):
    result = await gateway.call_tool(name, arguments, raise_on_error=False)
    assert result.is_error, result.structured_content
    return ''.join(block.text for block in result.content if block.type == 'text')

def error(response, status, code=None, forbidden=()):
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {'error'} and set(body['error']) == {'code', 'message', 'request_id'}
    assert code is None or body['error']['code'] == code, body
    for marker in forbidden:
        assert marker not in response.text, marker
    return body

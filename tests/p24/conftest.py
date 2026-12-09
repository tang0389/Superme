"""P24 fixtures: P19's in-process app (create_app(..., require_token=False, enable_new_clients=True), MemoryKeyring, TestClient) and P11's
Agent on the real /mcp route, over a self-made Library in the runner's basetemp: raw/ registered as Raw (heading and <a id> anchors, PDFs,
an image, an _assets directory, private/ to hide, files named with sentinels so an address can be looked for in everything an Agent got),
Shelf and an unregistered outputs/. Response fields and HTTP paths the contract
leaves open live in the accessors below; adapting to the implementation touches only them."""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import re
import threading
from urllib.parse import quote, unquote

import pytest

from superme.core.credentials import MemoryKeyring

from p11.conftest import BASE, Agent
from p19.conftest import FOLDERS, PDF_PAGES, client, data_dir, hide, inside, ok, pdf, restore, sandbox  # noqa: F401

WIKI, READ, WRITE = '/api/v1/library/wiki', 'library_wiki_read', 'library_wiki_write'
SENTINELS = ('kestrel', 'heron', 'plover')  # only in names of files an Agent must not see (hidden, deleted, dangling)
DAPO_MD = '# DAPO notes\n\n## Clip-Higher\nDAPO raises the upper clip range.\n\n## Token-level loss\nLonger answers weigh more.\n'
RAW = {'rl/dapo.md': DAPO_MD, 'rl/grpo.md': '# GRPO\n\nGroup relative advantages replace the value model.\n',
       'rl/heron.md': '# Heron\n\nA note that will be deleted.\n', 'rl/plover.md': '# Plover\n\nA note a dangling link replaces.\n',
       'private/kestrel.md': '# Kestrel\n\nPolicy entropy drops sharply.\n', '_assets/style.css': 'body { margin: 0; }\n',
       'imgs/fig1.png': '\x89PNG p24 figure one'}

@pytest.fixture
def lib(tmp_path):
    root = inside(tmp_path) / 'fixture'
    for path, text in RAW.items():
        (root / 'raw' / path).parent.mkdir(parents=True, exist_ok=True)
        (root / 'raw' / path).write_text(text)
    (root / 'raw/papers').mkdir()
    pdf(root / 'raw/papers/dapo.pdf', PDF_PAGES)
    pdf(root / 'raw/papers/DAPO 2025.pdf', [[[('F1', 'DAPO camera-ready version, 2025.')]], [[('F1', 'Second page.')]]])
    (root / 'Shelf').mkdir()
    (root / 'Shelf/survey.md').write_text('# Survey\n\n## Variants\nMost GRPO variants change the clipping range.\n')
    (root / 'outputs').mkdir()
    (root / 'outputs/run1.md').write_text('# Run 1\n')
    return root

def register(active, lib, name, directory=None):
    return ok(active.post(FOLDERS, json={'path': str(lib / (directory or name)), 'name': name, 'description': f'{name} files'}), 201)

@pytest.fixture
def folders(client, lib):
    """Raw (the raw/ directory) and Shelf, registered by the user; -> {name: Folder}."""
    return {'Raw': register(client, lib, 'Raw', 'raw'), 'Shelf': register(client, lib, 'Shelf')}

@contextmanager
def opened(path):
    """The app on a data directory of its own (stopped between openings, for backups and restores)."""
    from fastapi.testclient import TestClient
    from superme.app import create_app
    app = create_app(data_dir=inside(path), require_token=False, enable_new_clients=True, keyring=MemoryKeyring())
    with TestClient(app, base_url=BASE, raise_server_exceptions=False) as active:
        yield active

def lk(folder, path):
    """§0.3: a raw link target, URL-encoded."""
    return f'library:{quote(folder)}/{quote(path)}'

def raws(text):
    """Readable raw link targets in order, as 'Folder/path' (anchor and page dropped, decoded, no trailing slash)."""
    return [unquote(target.split('#')[0]).rstrip('/') for target in re.findall(r'library:([^)\s>]+)', text)]

def holes(text):
    """§5 placeholders in order: (V, N), N counted from 1 over all raw links of version V."""
    return [(int(v), int(n)) for v, n in re.findall(r'unavailable:(\d+)\.(\d+)', text)]

def tree(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(Path(root).rglob('*')) if p.is_file() and not p.is_symlink()}

class Wiki:
    """library_wiki_read / library_wiki_write for one MCP client (its clientInfo.name is the editor's name, §2); `seen` keeps every
    result and error text the Agent got."""
    def __init__(self, active, name='codex'):
        self.agent, self.seen = Agent(active, name), []

    def call(self, tool, arguments):
        message = self.agent.request('tools/call', {'name': tool, 'arguments': arguments})
        if 'error' in message:
            out = True, json.dumps(message['error'])
        else:
            result = message['result']
            text = ''.join(block.get('text', '') for block in result['content'] if block.get('type') == 'text')
            out = (True, text) if result.get('isError') else (False, result.get('structuredContent') or json.loads(text))
        self.seen.append(out[1])
        return out

    def read(self, **arguments):
        failed, value = self.call(READ, arguments)
        assert not failed, value
        return value

    def missing(self, **arguments):
        failed, text = self.call(READ, arguments)
        assert failed, text
        return text

    def write(self, op, **arguments):
        failed, value = self.call(WRITE, {'op': op, **arguments})
        assert not failed, value
        return value

    def refused(self, op, **arguments):
        failed, text = self.call(WRITE, {'op': op, **arguments})
        assert failed, text
        return text

    def create(self, page, text):
        return version(self.write('create', page=page, text=text))

    def edit(self, page, base, **form):
        return version(self.write('edit', page=page, base_version=base, **form))

    def whole(self, page):
        """The page as the Agent reads it, following start_line; -> (text, version)."""
        value = self.read(page=page)
        parts = [text(value)]
        while following(value):
            value = self.read(page=page, start_line=following(value))
            parts.append(text(value))
        return '\n'.join(parts), version(value)

    def leaked(self):
        """Sentinel file names in anything this Agent received (results, history, search, errors)."""
        return [word for word in SENTINELS if word in json.dumps(self.seen, ensure_ascii=False)]

# --- §4 result shapes -------------------------------------------------------------------------------------------------------------
def version(value):  # page read, version read and write result
    return value['version']

def text(value):
    return value['text']

def following(value):  # the start_line to continue with, None at the end
    return value.get('next_start_line')

def unreadable(value):  # write result: numbers of the raw links the Agent cannot read
    return value['unavailable']

def index(value):  # read without arguments: INDEX text and {name: (size in bytes, last client, last time)}
    body = value['index'] and text(value['index'])  # adapted: INDEX comes as a page read
    return body, {row['name']: (row['size'], row['updated_by'], row['updated_at']) for row in value['pages']}

def hits(value):  # search: (page, line text)
    return [(hit['page'], hit['text']) for hit in value['hits']]  # adapted: `hits`

def history(value):  # history list: [(version, op, name, client)], next cursor for `before`
    rows = value['versions']  # adapted: `versions` and `more`; `before` is a version number
    return [(row['version'], row['op'], row['name'], row['client']) for row in rows], rows[-1]['version'] if value['more'] else None

# --- §7 HTTP (UI only) ------------------------------------------------------------------------------------------------------------
def ui_list(active):
    return ok(active.get(f'{WIKI}/pages'))['pages']  # adapted: `pages`

def ui_id(active, name):
    return quote(name, safe='')  # adapted: the routes take the page name

def ui_page(active, name):
    return ok(active.get(f'{WIKI}/pages/{ui_id(active, name)}'))

def ui_text(active, name):
    return ui_page(active, name)['text']

def ui_head(active, name):  # §7 page head: version, last client, last time
    page = ui_page(active, name)
    return page['version'], page['updated_by'], page['updated_at']

def ui_marks(page):
    """{N: 'hidden' | 'unavailable'} for the raw links the UI marks (counted from 1); readable links are not listed."""
    states = {n: page['links'][target] for n, target in enumerate(raws(page['text']), 1)}  # adapted: a state per folder/path
    return {n: 'unavailable' if state == 'missing' else state for n, state in states.items() if state != 'ok'}

def ui_history(active, name):
    rows, value = [], {'more': True}
    while value['more']:  # adapted: `versions`, `more` and `before`
        value = ok(active.get(f'{WIKI}/pages/{ui_id(active, name)}/history', params={'before': rows[-1][0]} if rows else {}))
        rows += [(row['version'], row['op'], row['client']) for row in value['versions']]
    return rows

def ui_version(active, name, number):
    return ok(active.get(f'{WIKI}/pages/{ui_id(active, name)}/versions/{number}'))['text']

def ui_delete(active, name):
    response = active.delete(f'{WIKI}/pages/{ui_id(active, name)}')
    assert response.status_code == 204, response.text

def ui_restore(active, name, number):  # History "Restore this version" -> the new version
    return ok(active.post(f'{WIKI}/pages/{ui_id(active, name)}/versions/{number}/restore'))['version']

def restored_pages(printed):  # §8: the wiki page count in what a restore prints
    found = re.search(r'(\d+) wiki pages?', printed)
    return found and int(found.group(1))

def during_lookup(monkeypatch, action):
    """Runs `action` (another Agent's write) once, in a thread of its own, while a read is looking for a moved file by content (the
    library.Finder shared with the graph, contract §1), and waits up to 20 s for it; -> a function giving the action's result (None if it
    could not finish meanwhile)."""
    from superme.core import library
    real, box = library.Finder.copies, {}
    def copies(self, *args, **kwargs):
        if 'thread' not in box:
            box['thread'] = threading.Thread(target=lambda: box.update(result=action()), daemon=True)
            box['thread'].start()
            box['thread'].join(20)
        return real(self, *args, **kwargs)
    monkeypatch.setattr(library.Finder, 'copies', copies)
    return lambda: box.get('result')

"""Fixtures: the in-process app (create_app(..., require_token=False, enable_new_clients=True), MemoryKeyring, TestClient), its self-made
Library in tmp_path and its Graph helper on the real /mcp route. Every problem, finding and relation passes its evidence, so the shared
fixture paper (made without a node, refused) is never written. Every path stays in the runner's basetemp."""
from __future__ import annotations

from graph_core.conftest import GRAPH, Graph, client, data_dir, folders, hide, http_log, items, lib, ok, quoted, sandbox, strings, where  # noqa: F401
from graph_core.test_hidden import CLIP, PRIVATE  # noqa: F401

CLIPQ = quoted('Wiki', 'rl/dapo.md', CLIP, anchor='Clip-Higher')

def lookup(client, folder, path):
    """GET /graph/papers?folder=<id>&path=<path> -> {paper id: {ids of the nodes it appears on}}."""
    return {p['paper']['id']: {u['node']['id'] for u in p['uses']} for p in items(ok(client.get(f'{GRAPH}/papers', params={'folder': folder, 'path': path})))}  # adapted: {paper, uses: [{node, role}]}

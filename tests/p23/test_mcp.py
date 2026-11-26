"""Contract §5 in process, SUPERME_WORKSPACE_ROOT standing for home as the packaged window sets it (§4): an MCP working directory stays inside
home and defaults to it; without a process bytecode prefix (-I -B) MCP bytecode goes to <data_dir>/mcp/pycache, never <home>/.cache."""
from __future__ import annotations

from pathlib import Path
import sys

from .conftest import SERVERS, probe_config, probed


def test_mcp_working_directory_defaults_to_home_and_must_stay_inside_it(start, sandbox):
    home, outside = sandbox, sandbox.parent / 'p23-outside-home'
    outside.mkdir()
    with start() as active:
        for cwd in (str(outside), str(home / 'fixture/../../p23-outside-home')):
            assert active.post(SERVERS, json={'name': 'p23 outside', 'config': probe_config(home, cwd=cwd)}).status_code == 422
        assert active.get(SERVERS).json()['items'] == [] and list(outside.iterdir()) == []
        assert Path(probed(active, home)['cwd']) == home.resolve()
        assert Path(probed(active, home, cwd=str(home / 'fixture'))['cwd']) == (home / 'fixture').resolve()


def test_mcp_bytecode_goes_to_the_data_dir_when_the_process_has_no_prefix(start, sandbox, data_dir, monkeypatch):
    assert sys.pycache_prefix  # the runner's development prefix
    with start() as active:
        assert Path(probed(active, sandbox)['prefix']) == Path(sys.pycache_prefix)  # development: unchanged
    monkeypatch.delenv('PYTHONPYCACHEPREFIX', raising=False)
    monkeypatch.setattr(sys, 'pycache_prefix', None)  # as under -I -B: no prefix, no bytecode written by the backend itself
    monkeypatch.setattr(sys, 'dont_write_bytecode', True)
    with start() as active:
        seen = probed(active, sandbox)
    cache = data_dir / 'mcp/pycache'
    assert Path(seen['prefix']) == cache.resolve()
    assert any(cache.rglob('*.pyc'))  # the child really cached its imports there
    assert not (sandbox / '.cache').exists()

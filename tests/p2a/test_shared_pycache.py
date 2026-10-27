"""Frozen managed-bytecode-cache reuse without widening execution or path policy."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest

from .helpers import BASE,create,error,get,write
from .test_audit_regressions import cleanup_pid,owned_pids
from .test_marker_ownership import read_events

FIXTURE=Path(__file__).parent/'fixtures/contract_upstream.py'


def fixture_config(root):
    root.mkdir()
    events=root/'events.jsonl'
    payload=root/'fixture.json'
    payload.write_text(json.dumps({'tools':[{'name':'cache_probe','inputSchema':{'type':'object','properties':{}}}]}))
    return {'transport':'stdio','command':'python','args':[str(FIXTURE),str(events),str(payload)],'cwd':str(root)},events


def prepare_parent(monkeypatch,prefix):
    # sys.pycache_prefix is the parent value the product must inspect. Disable
    # only this test process's own bytecode writes so an unsafe prefix cannot
    # cause the test harness itself to touch a negative target during imports.
    monkeypatch.setattr(sys,'dont_write_bytecode',True)
    monkeypatch.setattr(sys,'pycache_prefix',prefix)
    for key in ('OPENAI_API_KEY','ANTHROPIC_API_KEY','AWS_SECRET_ACCESS_KEY','P2A_CACHE_TEST_TOKEN'):
        monkeypatch.setenv(key,'SYNTHETIC_CACHE_TOKEN')


def exercise_two(app_factory,data_dir,root):
    config,events=fixture_config(root)
    try:
        with TestClient(app_factory(data_dir),base_url='http://localhost') as client:
            for index in range(2):
                item=create(client,config,name=f'cache fixture {index}')
                saved=write(client,item,'test',{})
                assert saved['tested'] and not saved['enabled']
        starts=[row for row in read_events(events) if row['event']=='start']
        assert len(starts)==2
        return starts
    finally:
        for pid in owned_pids(read_events(events)):
            cleanup_pid(pid)


def assert_isolated(starts,sandbox):
    for row in starts:
        assert not any(row['secrets'].values())
        for value in row['paths'].values():
            assert value and Path(value).is_absolute() and Path(value).resolve().is_relative_to(sandbox)
        assert row['paths']['TMPDIR']==row['paths']['TMP']==row['paths']['TEMP']
    for key in ('TMPDIR','XDG_CACHE_HOME','XDG_CONFIG_HOME','XDG_DATA_HOME'):
        assert starts[0]['paths'][key]!=starts[1]['paths'][key],f'{key} must remain resource-local'


def test_safe_absolute_parent_pycache_reused_across_resources(app_factory,data_dir,sandbox,monkeypatch):
    target=sandbox/'approved-parent-pycache'
    target.mkdir()
    marker=target/'preserve-marker'
    marker.write_bytes(b'Keep existing cache contents')
    prepare_parent(monkeypatch,str(target))
    starts=exercise_two(app_factory,data_dir,sandbox/'cache-fixture')
    assert marker.read_bytes()==b'Keep existing cache contents'
    assert_isolated(starts,sandbox)
    assert all(Path(row['paths']['PYTHONPYCACHEPREFIX']).resolve()==target for row in starts)


@pytest.mark.parametrize('kind',['none','relative','outside','symlink','file'])
def test_unusable_parent_prefix_uses_safe_workspace_fallback(app_factory,data_dir,sandbox,monkeypatch,kind):
    marker=None
    outside=None
    link=None
    if kind=='none':
        prefix=None
    elif kind=='relative':
        target=sandbox/'relative-parent-prefix'
        target.mkdir()
        marker=target/'preserve-marker';marker.write_bytes(b'Keep target')
        monkeypatch.chdir(sandbox)
        prefix='relative-parent-prefix'
    elif kind=='outside':
        # Outside only the narrowed runtime root; still in the real project.
        outside=sandbox.parent/'outside-runtime-cache'
        outside.mkdir()
        marker=outside/'preserve-marker';marker.write_bytes(b'Keep target')
        prefix=str(outside)
    elif kind=='symlink':
        target=sandbox/'inside-link-target'
        target.mkdir()
        marker=target/'preserve-marker';marker.write_bytes(b'Keep target')
        link=sandbox/'parent-cache-link'
        link.symlink_to(target,target_is_directory=True)
        prefix=str(link)
    else:
        marker=sandbox/'parent-cache-file';marker.write_bytes(b'Keep target')
        prefix=str(marker)
    prepare_parent(monkeypatch,prefix)
    starts=exercise_two(app_factory,data_dir,sandbox/'cache-fixture')
    if marker is not None:
        assert marker.read_bytes()==b'Keep target'
        if kind in {'relative','outside','symlink'}:
            assert list(marker.parent.iterdir())==[marker],'Rejected cache target must not receive bytecode'
    if link is not None:
        assert link.is_symlink()
    expected=sandbox/'.cache/pycache/subergar'
    assert_isolated(starts,sandbox)
    assert all(Path(row['paths']['PYTHONPYCACHEPREFIX']).resolve()==expected for row in starts)


def test_unsafe_fallback_refused_without_touching_target_or_starting_upstream(app_factory,data_dir,sandbox,monkeypatch):
    from subergar.core.errors import HubError
    target=sandbox.parent/'outside-fallback-target'
    target.mkdir()
    marker=target/'preserve-marker';marker.write_bytes(b'Keep fallback target')
    fallback=sandbox/'.cache/pycache/subergar'
    fallback.parent.mkdir(parents=True)
    fallback.symlink_to(target,target_is_directory=True)
    prepare_parent(monkeypatch,None)
    config,events=fixture_config(sandbox/'cache-fixture')
    try:
        try:
            with TestClient(app_factory(data_dir),base_url='http://localhost',raise_server_exceptions=False) as client:
                item=create(client,config)
                response=client.post(f"{BASE}/{item['id']}/test",json={'expected_version':1})
                assert response.status_code in {400,502},response.text
                error(response,response.status_code)
                assert not get(client,item)['tested']
        except HubError as exc:
            # Validating the unsafe fallback at startup is also a safe refusal.
            assert exc.code
        assert not any(row['event']=='start' for row in read_events(events))
        assert fallback.is_symlink()
        assert list(target.iterdir())==[marker]
        assert marker.read_bytes()==b'Keep fallback target'
    finally:
        for pid in owned_pids(read_events(events)):
            cleanup_pid(pid)

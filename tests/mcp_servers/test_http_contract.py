"""HTTP/DTO/CAS/security acceptance; no candidate internals."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import threading
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from .helpers import BASE, create, error, get, request_id, server, discover, write


def test_save_import_edit_list_select_disable_delete_never_execute(client, upstream, monkeypatch):
    attempts=[]
    def forbidden(*args,**kwargs):
        attempts.append(True)
        raise AssertionError('Non-executing operation touched process/network')
    for owner, name in [(subprocess,'Popen'),(socket.socket,'connect'),(socket,'create_connection'),(os,'system')]:
        monkeypatch.setattr(owner,name,forbidden)
    item=create(client,upstream.config)
    assert client.get(BASE).json()=={'items':[item]}
    assert get(client,item)==item
    updated=client.patch(f"{BASE}/{item['id']}",json={'expected_version':1,'name':'renamed'})
    assert updated.status_code==200
    item=server(updated.json(),2)
    item=write(client,item,'tools',{'selected_tools':[]})
    item=write(client,item,'enabled',{'enabled':False})
    imported=client.post('/api/v1/mcp/import',json={'document':{'mcpServers':{
        'first':{'command':'python','args':['NEVER_EXECUTE_SENTINEL']},
        'second':{'type':'http','url':'http://127.0.0.1:9/mcp'}}}})
    assert imported.status_code==201,imported.text
    for value in imported.json()['items']:
        assert server(value)['enabled'] is False
    assert client.delete(f"{BASE}/{item['id']}",params={'expected_version':item['version']}).status_code==204
    assert not attempts and not upstream.events.exists()


def test_enable_requires_successful_test_and_selection_without_version_increment(client,upstream):
    item=create(client,upstream.config)
    error(client.put(f"{BASE}/{item['id']}/enabled",json={'expected_version':1,'enabled':True}),409)
    assert get(client,item)==item
    item=write(client,item,'test',{})
    assert item['tested'] is True and item['enabled'] is True  # the first discovery selects every tool and enables
    assert all(tool['selected'] for tool in item['tools'])
    item=write(client,item,'tools',{'selected_tools':[]})
    assert item['enabled'] is False
    error(client.put(f"{BASE}/{item['id']}/enabled",json={'expected_version':item['version'],'enabled':True}),409)
    assert get(client,item)==item


@pytest.mark.parametrize('bad_config',[
    {}, {'transport':'sse','url':'http://127.0.0.1/mcp'},
    {'transport':'stdio','command':''}, {'transport':'stdio','command':'python','args':'x'},
    {'transport':'stdio','command':'python','args':[1]},
    {'transport':'stdio','command':'python','args':['x\x00y']},
    {'transport':'stdio','command':'python\x00'},
    {'transport':'stdio','command':'python','url':'http://127.0.0.1/mcp'},
    {'transport':'stdio','command':'python','env':{'BAD NAME':'SECRET_VALIDATION_SENTINEL'}},  # allows env; names must be valid
    {'transport':'stdio','command':'python','shell':True},
    {'transport':'stdio','command':'python','headers':{'Authorization':'SECRET_VALIDATION_SENTINEL'}},
    {'transport':'stdio','command':'python','args':['x']*129},
    {'transport':'stdio','command':'python','args':['x'*32769]},
    {'transport':'streamable-http','url':'file:///SECRET_VALIDATION_SENTINEL'},
    {'transport':'streamable-http','url':'http://remote.invalid/mcp'},
    {'transport':'streamable-http','url':'http://user:SECRET_VALIDATION_SENTINEL@127.0.0.1/mcp'},
    {'transport':'streamable-http','url':'http://127.0.0.1/mcp?token=SECRET_VALIDATION_SENTINEL'},
    {'transport':'streamable-http','url':'http://127.0.0.1/mcp#SECRET_VALIDATION_SENTINEL'},
    {'transport':'streamable-http','url':'http://127.0.0.1/mcp\x00'},
    {'transport':'streamable-http','url':'http://127.0.0.1/mcp','headers':{'X-Key':'SECRET_VALIDATION_SENTINEL\r\nX-Other: 1'}},  # allows headers; no CR/LF
    {'transport':'streamable-http','url':'https://remote.invalid/mcp','command':'python'},
])
def test_strict_config_rejects_without_echo_or_partial_write(client,bad_config):
    error(client.post(BASE,json={'name':'fixture','config':bad_config}),422,
          forbidden=('SECRET_VALIDATION_SENTINEL',))
    assert client.get(BASE).json()=={'items':[]}


def test_cwd_escape_rejected_but_outside_still_in_real_project(client,upstream,sandbox):
    outside=sandbox.parent/'outside-narrow-boundary'
    outside.mkdir()
    for cwd in [str(outside),str(sandbox/'unused/../../outside-narrow-boundary')]:
        error(client.post(BASE,json={'name':'fixture','config':{**upstream.config,'cwd':cwd}}),422,
              forbidden=('outside-narrow-boundary',))
    assert list(outside.iterdir())==[]


@pytest.mark.parametrize('bad_name',['',' '*4,'x'*81,'bad\x00name',None,True,12])
def test_names_remain_strict(client,upstream,bad_name):
    error(client.post(BASE,json={'name':bad_name,'config':upstream.config}),422)


@pytest.mark.parametrize('entries',[
    {'good':{'command':'python'},'bad':{'command':'python','env':{'1BAD':'x'}}},  # env is imported, invalid names are not
    {'good':{'url':'http://127.0.0.1:9/mcp'},'bad':{'type':'sse','url':'http://127.0.0.1:9/mcp'}},
    {'good':{'command':'python'},'bad':{'command':'python','headers':{}}},
    {'good':{'command':'python'},'bad':{'command':'python','unknown':'SECRET_IMPORT_SENTINEL'}},
    {f'service {i}':{'command':'python'} for i in range(33)},
])
def test_import_is_whole_document_validation_and_atomic(client,entries):
    error(client.post('/api/v1/mcp/import',json={'document':{'mcpServers':entries}}),422,
          forbidden=('SECRET_IMPORT_SENTINEL',))
    assert client.get(BASE).json()=={'items':[]}
    assert client.get('/api/v1/resources').json()=={'items':[]}


@pytest.mark.parametrize('value',[True,False,0,-1,'1',1.5,None])
def test_versions_are_strict_positive_integers(client,upstream,value):
    item=create(client,upstream.config)
    url=f"{BASE}/{item['id']}"
    for path,payload in [('/test',{}),('/enabled',{'enabled':False}),('/tools',{'selected_tools':[]})]:
        method=client.post if path=='/test' else client.put
        error(method(url+path,json={'expected_version':value,**payload}),422)
    error(client.patch(url,json={'expected_version':value,'name':'change'}),422)
    assert get(client,item)==item


@pytest.mark.parametrize('value',[0,1,'false',None,[],{}])
def test_enabled_is_strict_bool(client,upstream,value):
    item=create(client,upstream.config)
    error(client.put(f"{BASE}/{item['id']}/enabled",json={'expected_version':1,'enabled':value}),422)
    assert get(client,item)==item


def test_all_mutation_payloads_reject_unknown_fields_and_empty_patch(client,upstream):
    item=create(client,upstream.config)
    url=f"{BASE}/{item['id']}"
    error(client.patch(url,json={'expected_version':1}),422)
    for path,payload in [('/test',{}),('/tools',{'selected_tools':[]}),('/enabled',{'enabled':False})]:
        method=client.post if path=='/test' else client.put
        error(method(url+path,json={'expected_version':1,'extra':'NO_ECHO_SENTINEL',**payload}),422,
              forbidden=('NO_ECHO_SENTINEL',))
    assert get(client,item)==item


def test_version_conflict_unknown_duplicate_selection_and_managed_resource_guard(client,upstream):
    item=discover(client,upstream)
    for names in [['unknown'],['echo','echo']]:
        error(client.put(f"{BASE}/{item['id']}/tools",json={'expected_version':item['version'],'selected_tools':names}),422)
    assert get(client,item)==item
    error(client.patch(f"{BASE}/{item['id']}",json={'expected_version':1,'description':'stale'}),409,'version_conflict')
    error(client.delete(f"{BASE}/{item['id']}",params={'expected_version':1}),409,'version_conflict')
    generic=f"/api/v1/resources/{item['id']}"
    error(client.patch(generic,json={'expected_version':item['version'],'changes':{'enabled':True}}),409,'managed_resource')
    error(client.delete(generic,params={'expected_version':item['version']}),409,'managed_resource')
    projected=client.get(generic).json()
    for key in ('id','name','status','enabled','version'):
        assert projected[key]==item[key]
    assert get(client,item)==item


def test_name_description_edits_preserve_test_but_config_edit_clears_atomically(client,upstream):
    item=discover(client,upstream)
    item=write(client,item,'tools',{'selected_tools':['echo']})
    item=write(client,item,'enabled',{'enabled':True})
    response=client.patch(f"{BASE}/{item['id']}",json={'expected_version':item['version'],'name':'New name','description':'New description'})
    assert response.status_code==200
    edited=server(response.json(),item['version']+1)
    assert edited['tested'] and edited['enabled'] and edited['tools']==item['tools']
    before=len(upstream.read('start'))
    response=client.patch(f"{BASE}/{item['id']}",json={'expected_version':edited['version'],'config':{**upstream.config,'args':upstream.config['args']+['unused']}})
    assert response.status_code==200
    edited=server(response.json(),edited['version']+1)
    assert not edited['tested'] and edited['enabled'] and edited['tools']==item['tools']  # switch and selection stay; served again only after a test
    assert edited['status']=='unconfigured'
    assert len(upstream.read('start'))==before
    # A failed test keeps the switch and the selection; tested=false keeps it off the gateway
    response=client.patch(f"{BASE}/{item['id']}",json={'expected_version':edited['version'],'config':{**upstream.config,'command':'/nonexistent/superme-mcp'}})
    edited=server(response.json(),edited['version']+1)
    assert client.post(f"{BASE}/{item['id']}/test",json={'expected_version':edited['version']}).status_code>=500
    failed=client.get(f"{BASE}/{item['id']}").json()
    assert failed['enabled'] and not failed['tested'] and failed['tools']==item['tools']


def test_compare_and_swap_has_one_winner(client,upstream):
    item=create(client,upstream.config)
    barrier=threading.Barrier(8)
    def update(i):
        barrier.wait(timeout=10)
        return client.patch(f"{BASE}/{item['id']}",json={'expected_version':1,'name':f'winner {i}'})
    with ThreadPoolExecutor(max_workers=8) as pool:
        responses=list(pool.map(update,range(8)))
    statuses=[r.status_code for r in responses]
    evidence=[{'status':r.status_code,'error':r.json().get('error')} for r in responses]
    assert statuses.count(200)==1,evidence
    assert statuses.count(409)==7,evidence
    assert get(client,item)['version']==2


@pytest.mark.parametrize('header',[{'Host':'evil.example'},{'Origin':'https://evil.example'},{'Origin':'null'}])
def test_management_origin_host_protection_precedes_persistence(client,upstream,header):
    response=client.post(BASE,json={'name':'must not save','config':upstream.config},headers=header)
    error(response,400 if 'Host' in header else 403,forbidden=('evil.example',))
    assert client.get(BASE).json()=={'items':[]}


def test_restart_preserves_config_selection_switch_without_any_execution(app_factory,data_dir,upstream):
    with TestClient(app_factory(data_dir),base_url='http://localhost') as active:
        item=discover(active,upstream)
        item=write(active,item,'tools',{'selected_tools':['echo']})
        item=write(active,item,'enabled',{'enabled':True})
    starts=len(upstream.read('start'))
    with TestClient(app_factory(data_dir),base_url='http://localhost') as active:
        assert get(active,item)==item
        assert len(upstream.read('start'))==starts
        assert active.get('/api/v1/settings').json()['schema_version']==1
        assert active.get('/ready').json()['schema_version'] == 24
    with sqlite3.connect(data_dir/'state/superme.sqlite') as db:
        assert db.execute('PRAGMA user_version').fetchone() == (24,)
        assert db.execute('PRAGMA foreign_key_check').fetchall()==[]


def test_actual_frozen_v1_database_migrates_without_replacing_old_resources(app_factory,data_dir):
    fixture=Path(__file__).parent/'fixtures'
    database=data_dir/'state/superme.sqlite'
    database.parent.mkdir(parents=True)
    with sqlite3.connect(database) as db:
        db.executescript((fixture/'v1.sql').read_text())
    expected=json.loads((fixture/'v1-resources.json').read_text())
    for _ in range(2):
        with TestClient(app_factory(data_dir),base_url='http://localhost') as active:
            actual=active.get('/api/v1/resources').json()['items']
            assert sorted(actual,key=lambda x:x['id'])==sorted(expected,key=lambda x:x['id'])
            assert active.get(BASE).json()=={'items':[]}
        with sqlite3.connect(database) as db:
            assert db.execute('PRAGMA user_version').fetchone() == (24,)
            assert db.execute('PRAGMA integrity_check').fetchone()==('ok',)


def test_nonexistent_server_routes_are_safe_uniform_errors(client):
    url=f'{BASE}/{uuid4()}'
    for response in [client.get(url),client.patch(url,json={'expected_version':1,'name':'x'}),
                     client.post(url+'/test',json={'expected_version':1}),
                     client.put(url+'/tools',json={'expected_version':1,'selected_tools':[]}),
                     client.put(url+'/enabled',json={'expected_version':1,'enabled':False}),
                     client.delete(url,params={'expected_version':1})]:
        error(response,404,'not_found')


INSTALLED = 'installer_not_supported'


@pytest.mark.parametrize('command',['npx','uvx','/opt/homebrew/bin/npx'])
def test_a_command_that_downloads_the_server_is_refused_when_saved(client,command):
    config={'transport':'stdio','command':command,'args':['NEVER_INSTALL_SENTINEL']}
    error(client.post(BASE,json={'name':'x','config':config}),422,INSTALLED,forbidden=('NEVER_INSTALL_SENTINEL',))
    item=create(client,{'transport':'stdio','command':'python'})
    error(client.patch(f"{BASE}/{item['id']}",json={'expected_version':1,'config':config}),422,INSTALLED)
    assert client.get(BASE).json()=={'items':[item]}
    imported=client.post('/api/v1/mcp/import',json={'document':{'mcpServers':{
        'downloads':{'command':command,'args':['NEVER_INSTALL_SENTINEL']},'kept':{'command':'python'}}}})
    assert imported.status_code==201 and [value['name'] for value in imported.json()['items']]==['kept']
    skipped,=imported.json()['skipped']
    assert (skipped['name'],skipped['code'])==('downloads',INSTALLED) and 'install' in skipped['message']


def test_an_npx_server_saved_by_an_earlier_version_fails_its_test_without_spawning(client,monkeypatch):
    attempts=[]
    def forbidden(*args,**kwargs):
        attempts.append(True)
        raise AssertionError('Unsupported installer was launched')
    item=create(client,{'transport':'stdio','command':'python','args':['NEVER_INSTALL_SENTINEL']})
    with client.app.state.runtime._store.transaction(write=True) as connection:
        connection.exec_driver_sql("UPDATE mcp_servers SET config=json_set(config,'$.command','npx')")
    renamed=client.patch(f"{BASE}/{item['id']}",json={'expected_version':1,'name':'renamed'})  # still editable
    assert renamed.status_code==200
    monkeypatch.setattr(subprocess,'Popen',forbidden)
    response=client.post(f"{BASE}/{item['id']}/test",json={'expected_version':2})
    error(response,502,'unsupported_launcher',forbidden=('NEVER_INSTALL_SENTINEL',))
    saved=get(client,item)
    assert not saved['tested'] and saved['last_error']['code']=='unsupported_launcher'
    assert not attempts


def test_a_tool_name_made_unique_keeps_to_fifty_characters():
    from superme.core.mcp_manager import name_tools
    found = [{'name': 'a_very_long_tool_name_that_goes_on_and_on_' + end} for end in ('one', 'two', 'six')]
    name_tools({'id': str(uuid4()), 'name': 'A server with a long name', 'tools': []}, found, set())
    names = [tool['gateway_name'] for tool in found]
    assert len(set(names)) == 3 and max(map(len, names)) == 50

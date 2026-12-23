"""Each agent session keeps one session with every server it calls; what an agent does never reaches another agent's session."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import signal
import sys
import time

import pytest

from superme.core import mcp_sessions
from superme.core.credentials import MemoryKeyring

from .helpers import BASE, create, discover, enabled, gateway_name, get, write

HEADERS={'accept':'application/json, text/event-stream'}


@pytest.fixture
def client(data_dir):
    from fastapi.testclient import TestClient
    from superme.app import create_app
    with TestClient(create_app(data_dir=data_dir,require_token=False,enable_new_clients=True,keyring=MemoryKeyring()),
                    base_url='http://127.0.0.1:8766') as active:
        yield active


class Agent:
    def __init__(self,client,name='agent'):
        self.client=client
        opened=client.post('/mcp',headers=HEADERS,json={'jsonrpc':'2.0','id':1,'method':'initialize','params':{
            'protocolVersion':'2025-06-18','capabilities':{},'clientInfo':{'name':name,'version':'1'}}})
        self.headers={**HEADERS,'mcp-session-id':opened.headers['mcp-session-id'],'mcp-protocol-version':'2025-06-18'}
        client.post('/mcp',headers=self.headers,json={'jsonrpc':'2.0','method':'notifications/initialized'})

    def call(self,item,message,delay=0,tool='echo'):
        arguments={'message':message,'delay':delay} if tool=='echo' else {}
        response=self.client.post('/mcp',headers=self.headers,json={'jsonrpc':'2.0','id':2,'method':'tools/call',
            'params':{'name':gateway_name(item,tool),'arguments':arguments}})
        return json.loads(next(line[5:] for line in response.text.splitlines() if line.startswith('data:')))['result']

    def instance(self,item,message='x',**options):
        result=self.call(item,message,**options)
        assert not result.get('isError'),result
        return result['structuredContent']['instance']

    def end(self):
        assert self.client.delete('/mcp',headers=self.headers).status_code in (200,204)


def running(pid):
    try:
        os.kill(pid,0)
    except ProcessLookupError:
        return False
    return True


def gone(pid,timeout=8):
    deadline=time.monotonic()+timeout
    while running(pid):
        assert time.monotonic()<deadline,f'{pid} is still running'
        time.sleep(.04)


def pid_of(upstream,instance):
    return next(event['pid'] for event in upstream.read('call') if event['instance']==instance)


def test_an_agent_keeps_its_session_and_shares_it_with_nobody(client,upstream):
    item=enabled(client,upstream)
    left,right=Agent(client),Agent(client)
    first=left.instance(item)
    other=right.instance(item)
    assert left.instance(item)==first and right.instance(item)==other and first!=other
    left.end()
    gone(pid_of(upstream,first))
    assert running(pid_of(upstream,other)) and right.instance(item)==other


@pytest.mark.parametrize('change',['switch','config','delete','client'])
def test_a_changed_server_or_a_switched_off_client_closes_the_sessions(client,upstream,change):
    item=enabled(client,upstream)
    agent=Agent(client)
    pid=pid_of(upstream,agent.instance(item))
    if change=='switch':
        write(client,item,'enabled',{'enabled':False})
    elif change=='config':
        assert client.patch(f"{BASE}/{item['id']}",json={'expected_version':item['version'],'config':{**upstream.config,'args':[*upstream.config['args'],'more']}}).status_code==200
    elif change=='delete':
        assert client.delete(f"{BASE}/{item['id']}",params={'expected_version':item['version']}).status_code==204
    else:
        who,=client.get('/api/v1/clients').json()['items']
        assert client.put(f"/api/v1/clients/{who['id']}/enabled",json={'enabled':False}).status_code==200
    gone(pid)
    assert agent.call(item,'after')['isError'] and 'after' not in {event['message'] for event in upstream.read('call')}


def test_a_dead_server_is_started_again_but_its_call_is_never_sent_twice(client,upstream):
    item=enabled(client,upstream)
    agent=Agent(client)
    first=agent.instance(item)
    os.kill(pid_of(upstream,first),signal.SIGKILL)
    gone(pid_of(upstream,first))
    time.sleep(.2)
    second=agent.instance(item,'again')
    assert second!=first
    with ThreadPoolExecutor() as pool:
        pending=pool.submit(agent.call,item,'only once',30)
        deadline=time.monotonic()+8
        while not any(event['message']=='only once' for event in upstream.read('call')):
            assert time.monotonic()<deadline
            time.sleep(.03)
        os.kill(pid_of(upstream,second),signal.SIGKILL)
        assert pending.result(timeout=15)['isError']
    assert agent.instance(item,'later') not in (first,second)
    assert [event['message'] for event in upstream.read('call')].count('only once')==1


def test_an_error_of_the_tool_keeps_the_session_and_a_timeout_drops_it(client,upstream,monkeypatch):
    from superme.core import mcp_manager
    item=discover(client,upstream)
    agent=Agent(client)
    first=agent.instance(item)
    assert agent.call(item,'',tool='fail')['isError'] and agent.instance(item)==first
    monkeypatch.setattr(mcp_manager,'CALL_TIMEOUT',1.0)
    assert agent.call(item,'slow',30)['isError']
    gone(pid_of(upstream,first))
    monkeypatch.setattr(mcp_manager,'CALL_TIMEOUT',60.0)
    assert agent.instance(item)!=first


def test_a_new_secret_opens_a_new_session(client,upstream):
    credential=client.post('/api/v1/credentials',json={'name':'k','secret':'one'}).json()
    item=create(client,{**upstream.config,'env':{'P2A_TOKEN':{'credential':credential['id']}}})
    item=write(client,item,'test',{})
    agent=Agent(client)
    first=agent.instance(item)
    assert agent.instance(item)==first
    client.app.state.credentials.write_secret(credential['id'],'two')
    assert agent.instance(item)!=first and get(client,item)['version']==item['version']


def test_unused_sessions_close_and_the_oldest_makes_room(client,upstream,monkeypatch):
    item=enabled(client,upstream)
    monkeypatch.setattr(mcp_sessions,'MAX_SESSIONS',2)
    agents=[Agent(client) for _ in range(3)]
    pids=[pid_of(upstream,agent.instance(item)) for agent in agents]
    gone(pids[0])
    assert running(pids[1]) and running(pids[2])
    monkeypatch.setattr(mcp_sessions,'IDLE_SECONDS',.3)
    gone(pid_of(upstream,agents[0].instance(item)))


async def test_a_session_that_is_closing_gets_no_new_call(monkeypatch):
    """An idle session leaves the pool when it starts to close, not once its server has gone."""
    from contextlib import asynccontextmanager
    monkeypatch.setattr(mcp_sessions,'IDLE_SECONDS',.05)
    opened,leave=[],asyncio.Event()

    class Client:
        transport=None
        def is_connected(self):
            return True

    @asynccontextmanager
    async def connect():
        opened.append(Client())
        try:
            yield opened[-1]
        finally:
            await leave.wait()  # a server that takes its time to go

    async def send(client):
        return client

    pool=mcp_sessions.SessionPool()
    first=await pool.call('agent','server',1,connect,send)
    await asyncio.sleep(.3)  # past the idle limit: the first session is closing
    try:
        assert await pool.call('agent','server',1,connect,send) is not first and len(opened)==2
    finally:
        leave.set()
        await pool.close()


def test_quitting_ends_the_servers_of_open_sessions(data_dir,upstream):
    from fastapi.testclient import TestClient
    from superme.app import create_app
    with TestClient(create_app(data_dir=data_dir,require_token=False,enable_new_clients=True),base_url='http://127.0.0.1:8766') as active:
        pid=pid_of(upstream,Agent(active).instance(enabled(active,upstream)))
        assert running(pid)
    gone(pid,timeout=1)


def test_a_python_given_by_its_path_is_used_as_written_and_commands_are_found_beside_homebrew(client,upstream,sandbox,monkeypatch):
    from superme.core import paths
    folder=sandbox/'venv/bin'
    folder.mkdir(parents=True)
    used=sandbox/'used'
    for name in ('python','npx'):
        (folder/name).write_text(f'#!/bin/sh\necho "$0 ${{PYTHONNOUSERSITE:-user}} $PATH" >> "{used}"\nexec "{sys.executable}" "$@"\n')
        (folder/name).chmod(0o755)
    for command in (str(folder/'python'),os.path.relpath(folder/'python',upstream.config['cwd'])):  # relative: from the working directory
        item=create(client,{**upstream.config,'command':command})
        assert write(client,item,'test',{})['tested'],command
        assert '/venv/bin/python user ' in used.read_text().splitlines()[-1],command  # with the user's own packages
    monkeypatch.setenv('PATH','/usr/bin:/bin')  # what the window gives the backend
    monkeypatch.setattr(paths,'EXTRA_PATH',(str(folder),))
    item=create(client,{**upstream.config,'command':'npx'})
    assert write(client,item,'test',{})['tested']
    name,_,path=used.read_text().splitlines()[-1].split(' ',2)
    assert Path(name).name=='npx' and path.split(':')[2]==str(folder)


async def test_a_name_taken_while_the_test_ran_gets_a_free_one(client,upstream):
    from superme.core.store import gateway_names
    item=create(client,upstream.config)
    manager=client.app.state.mcp_manager
    snapshot=manager.get(item['id'])
    tool={'description':None,'input_schema':{'type':'object'},'output_schema':None,'selected':False}
    other=enabled(client,upstream)
    name=gateway_name(other)
    result=await asyncio.to_thread(manager._finish_test,snapshot,[{**tool,'name':'echo','gateway_name':name}],None,None)
    assert result['tools'][0]['gateway_name']!=name
    with manager.store.transaction() as connection:
        assert name in gateway_names(connection,item['id'])


class Sessionless(Agent):
    """Protocol 2026-07-28: no handshake and no session id; every request says who it is from."""
    def __init__(self,client,name='agent'):
        self.client,self.name=client,name

    def call(self,item,message,delay=0,tool='echo'):
        return self.use(gateway_name(item,tool),{'message':message,'delay':delay})

    def use(self,name,arguments):
        response=self.client.post('/mcp',headers={**HEADERS,'mcp-protocol-version':'2026-07-28','mcp-method':'tools/call','mcp-name':name},json={
            'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':name,'arguments':arguments,'_meta':{
                'io.modelcontextprotocol/protocolVersion':'2026-07-28','io.modelcontextprotocol/clientCapabilities':{},
                'io.modelcontextprotocol/clientInfo':{'name':self.name,'version':'1'}}}})
        assert 'mcp-session-id' not in response.headers
        text=response.text
        return json.loads(text if text.startswith('{') else next(line[5:] for line in text.splitlines() if line.startswith('data:')))['result']


def test_a_client_whose_protocol_has_no_sessions_keeps_one_per_installation(client,upstream):
    item=enabled(client,upstream)
    one,other=Sessionless(client,'one'),Sessionless(client,'other')
    first=one.instance(item)
    assert one.instance(item)==first and other.instance(item)!=first
    who=next(entry for entry in client.get('/api/v1/clients').json()['items'] if entry['name']=='one')
    assert client.put(f"/api/v1/clients/{who['id']}/enabled",json={'enabled':False}).status_code==200
    gone(pid_of(upstream,first))
    assert client.put(f"/api/v1/clients/{who['id']}/enabled",json={'enabled':True}).status_code==200
    assert one.instance(item)!=first


def test_what_a_client_without_sessions_writes_carries_its_name(client):
    one=Sessionless(client,'one')
    for name,arguments in (('memory_remember',{'title':'T','approach':'A','scope':'s'}),('library_graph_write',{'op':'node','type':'technique','name':'N'})):
        result=one.use(name,arguments)
        assert not result.get('isError'),result
    [entry]=client.get('/api/v1/memory/entries').json()['items']
    assert entry['source_client']=='one'
    [node]=client.get('/api/v1/library/graph/nodes').json()['technique']['items']
    assert client.get(f"/api/v1/library/graph/nodes/{node['id']}").json()['node']['created_by']=='one'

"""Schema keyword positions differ from ordinary property names and instance data."""
from __future__ import annotations

import json
from pathlib import Path
import socket

from fastmcp import Client
import pytest

from .helpers import BASE,create,error,gateway_name,get,server,write
from .test_audit_regressions import cleanup_pid,owned_pids
from .test_marker_ownership import read_events
from .test_protocol_contract import gone

FIXTURE=Path(__file__).parent/'fixtures/contract_upstream.py'
LITERAL='urn:subergar:p2a:ordinary-instance-data'
EXTERNAL='urn:subergar:p2a:unavailable-external-schema'


def semantics(kind):
    if kind=='property_name':
        return {'type':'object','properties':{'$ref':{'type':'string'}},'required':['$ref'],
                'additionalProperties':False},{'$ref':LITERAL}
    if kind=='const_data':
        return {'type':'object','const':{'$ref':LITERAL}},{'$ref':LITERAL}
    if kind=='examples_data':
        return {'type':'object','properties':{'value':{'type':'string'}},'required':['value'],
                'examples':[{'value':'sample','$ref':LITERAL}]},{'value':'hello','$ref':LITERAL}
    if kind=='local_ref':
        return {'type':'object','$defs':{'text':{'type':'string'}},
                'properties':{'value':{'$ref':'#/$defs/text'}},'required':['value'],
                'additionalProperties':False},{'value':'local reference preserved'}
    if kind=='external_ref':
        return {'type':'object','properties':{'value':{'$ref':EXTERNAL}},'required':['value']},{'value':'never sent'}
    raise AssertionError(kind)


@pytest.mark.prepared_dependencies
@pytest.mark.parametrize('direction',['input','output'])
@pytest.mark.parametrize('kind',['property_name','const_data','examples_data','local_ref','external_ref'])
async def test_schema_positions_preserve_literals_and_local_refs_but_reject_external(client,sandbox,monkeypatch,kind,direction):
    root=sandbox/f'{kind}-{direction}'
    root.mkdir()
    events=root/'events.jsonl'
    schema,instance=semantics(kind)
    plain={'type':'object','properties':{}}
    expected_input=schema if direction=='input' else plain
    expected_output=schema if direction=='output' else plain
    config=root/'fixture.json'
    config.write_text(json.dumps({'tools':[{'name':'semantic','description':'Literal schema semantics',
        'inputSchema':expected_input,'outputSchema':expected_output}],'result':instance}))
    attempts=[]
    def forbidden_network(*args,**kwargs):
        attempts.append('network')
        raise AssertionError('Schema discovery/call attempted network access')
    monkeypatch.setattr(socket.socket,'connect',forbidden_network)
    monkeypatch.setattr(socket,'create_connection',forbidden_network)
    try:
        item=create(client,{'transport':'stdio','command':'python',
            'args':[str(FIXTURE),str(events),str(config)],'cwd':str(root)})
        response=client.post(f"{BASE}/{item['id']}/test",json={'expected_version':1})
        if kind=='external_ref':
            error(response,502)
            saved=get(client,item)
            assert not saved['tested'] and not saved['enabled'] and saved['version']==2
            assert saved['last_error']
            assert not any(record['event']=='call' for record in read_events(events))
        else:
            assert response.status_code==200,response.text
            item=server(response.json(),2)
            assert item['tools'][0]['input_schema']==expected_input
            assert item['tools'][0]['output_schema']==expected_output
            item=write(client,item,'tools',{'selected_tools':['semantic']})
            item=write(client,item,'enabled',{'enabled':True})
            async with Client(client.app.state.mcp) as gateway:
                tools=await gateway.list_tools()
                assert tools[0].input_schema==expected_input and tools[0].output_schema==expected_output
                result=await gateway.call_tool_mcp(gateway_name(item,'semantic'),instance)
                assert not result.is_error
                assert result.structured_content==instance
            calls=[record for record in read_events(events) if record['event']=='call']
            assert len(calls)==1 and calls[0]['arguments']==instance
        assert attempts==[]
        for pid in owned_pids(read_events(events)):
            await gone(pid)
    finally:
        for pid in owned_pids(read_events(events)):
            cleanup_pid(pid)

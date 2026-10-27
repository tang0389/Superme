"""Normal discovery, then a controlled delayed initialization and unread stdin."""
import json
import os
from pathlib import Path
import signal
import sys
import time

root=Path(sys.argv[1]).resolve()
assert root.is_relative_to(Path('/Users/me/Desktop/workspace/Subergar'))
control=json.loads((root/'control.json').read_text())
events=root/'events.jsonl'


def emit(event,**values):
    with events.open('a') as stream:
        stream.write(json.dumps({'event':event,'pid':os.getpid(),**values})+'\n')


def answer(identity,result=None,error=None):
    message={'jsonrpc':'2.0','id':identity}
    message['error' if error is not None else 'result']=error if error is not None else result
    print(json.dumps(message),flush=True)


emit('start',delay=control['init_delay'],pause=control['pause_after_initialize'])
if control['pause_after_initialize']:
    signal.signal(signal.SIGTERM,signal.SIG_IGN)
try:
    for line in sys.stdin:
        request=json.loads(line)
        if 'id' not in request:
            continue
        method=request.get('method')
        if method=='server/discover' and control.get('protocol','legacy')=='modern':
            # Public types and the pinned MCP 2.3.0 modern negotiation shape.
            from mcp.types import DiscoverResult
            from mcp.client.session import LATEST_MODERN_VERSION,SERVER_INFO_META_KEY
            time.sleep(control['init_delay'])
            result=DiscoverResult(supported_versions=[LATEST_MODERN_VERSION],capabilities={'tools':{}},
                meta={SERVER_INFO_META_KEY:{'name':'Owned budget fixture','version':'1.0'}})
            answer(request['id'],result.model_dump(by_alias=True,exclude_none=True))
            emit('initialized',protocol='modern')
            if control['pause_after_initialize']:
                emit('stdin_paused',protocol='modern')
                time.sleep(60)
                break
        elif method=='initialize':
            time.sleep(control['init_delay'])
            answer(request['id'],{'protocolVersion':request['params']['protocolVersion'],
                'capabilities':{'tools':{}},'serverInfo':{'name':'Owned budget fixture','version':'1.0'}})
            emit('initialized',protocol='legacy')
            if control['pause_after_initialize']:
                emit('stdin_paused')
                # A finite own-process hold; the gateway must enforce the much
                # shorter contract deadline and reclaim it before this ends.
                time.sleep(60)
                break
        elif method=='tools/list':
            result={'tools':[{'name':'hold_input','inputSchema':{'type':'object',
                'properties':{'text':{'type':'string','maxLength':4*1024*1024}},'required':['text'],
                'additionalProperties':False}}]}
            if control.get('protocol','legacy')=='modern':
                from mcp.types import ListToolsResult
                result=ListToolsResult.model_validate(result).model_dump(by_alias=True,exclude_none=True)
            answer(request['id'],result)
        elif method=='tools/call':
            emit('call')
            result={'content':[{'type':'text','text':'normal fixture result'}],'isError':False}
            if control.get('protocol','legacy')=='modern':
                from mcp.types import CallToolResult
                result=CallToolResult.model_validate(result).model_dump(by_alias=True,exclude_none=True)
            answer(request['id'],result)
        else:
            answer(request['id'],error={'code':-32601,'message':'Method not found'})
finally:
    emit('stop')

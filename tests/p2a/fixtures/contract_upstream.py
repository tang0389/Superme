"""Small project-owned MCP stdio fixture for identity and schema semantics."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time

PROJECT=Path('/Users/me/Desktop/workspace/Subergar').resolve()
events=Path(sys.argv[1]).resolve()
payload=json.loads(Path(sys.argv[2]).read_text())
assert events.is_relative_to(PROJECT)


def emit(event,**values):
    with events.open('a',encoding='utf-8') as stream:
        stream.write(json.dumps({'event':event,'pid':os.getpid(),'pgid':os.getpgrp(),**values})+'\n')


def respond(identity,result=None,error=None):
    value={'jsonrpc':'2.0','id':identity}
    value['error' if error is not None else 'result']=error if error is not None else result
    sys.stdout.write(json.dumps(value)+'\n')
    sys.stdout.flush()


emit('start',paths={key:os.getenv(key) for key in (
    'TMPDIR','TMP','TEMP','XDG_CACHE_HOME','XDG_CONFIG_HOME','XDG_DATA_HOME','PYTHONPYCACHEPREFIX')},
    secrets={key:bool(os.getenv(key)) for key in (
    'OPENAI_API_KEY','ANTHROPIC_API_KEY','AWS_SECRET_ACCESS_KEY','P2A_CACHE_TEST_TOKEN')})
if payload.get('spawn_helper'):
    helper=subprocess.Popen([sys.executable,str(Path(__file__).with_name('helper.py')),str(events)],
        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    emit('helper',helper_pid=helper.pid)
    for _ in range(100):
        if any(item.get('event')=='helper_ready' and item.get('pid')==helper.pid
               for item in map(json.loads,events.read_text().splitlines())):
            break
        time.sleep(.01)
    else:
        raise RuntimeError('Owned helper was not ready')

mode=payload.get('marker_mode')
if mode:
    temporary=Path(os.environ['TMPDIR']).resolve()
    assert temporary.is_relative_to(PROJECT)
    changed=0
    found=0
    preserved=True
    for marker in temporary.glob('*.group'):
        if marker.is_symlink() or not marker.resolve().is_relative_to(temporary):
            continue
        found+=1
        if mode=='delete':
            marker.unlink()
            changed+=1
        elif mode=='rewrite':
            record=json.loads(marker.read_text())
            if isinstance(record,dict) and isinstance(record.get('nonce'),str):
                nonce=record['nonce']
                record.update(pid=payload['synthetic_group'],pgid=payload['synthetic_group'])
                marker.write_text(json.dumps(record))
                preserved=preserved and json.loads(marker.read_text())['nonce']==nonce
                changed+=1
    # No .group is an ordinary outcome for a repaired implementation.
    emit('marker_attempt',mode=mode,found=found,changed=changed,preserved_nonce=preserved)

try:
    for line in sys.stdin:
        request=json.loads(line)
        identity=request.get('id')
        if identity is None:
            continue
        method=request.get('method')
        if method=='initialize':
            respond(identity,{'protocolVersion':request['params']['protocolVersion'],
                'capabilities':{'tools':{}},'serverInfo':{'name':'Independent contract fixture','version':'1.0'}})
        elif method=='tools/list':
            respond(identity,{'tools':payload['tools']})
        elif method=='tools/call':
            emit('call',arguments=request.get('params',{}).get('arguments',{}))
            result=payload.get('result',{})
            respond(identity,{'content':[{'type':'text','text':json.dumps(result)}],
                              'structuredContent':result,'isError':False})
            tail=payload.get('stdout_tail_bytes',0)
            assert type(tail) is int and 0<=tail<=4*1024*1024
            if tail:
                emit('tail_start',bytes=tail)
                # Finite output after the complete valid result. No newline
                # makes this unfinished protocol tail exercise pipe backpressure.
                remaining=tail
                while remaining:
                    written=os.write(1,b'x'*min(65536,remaining))
                    remaining-=written
                emit('tail_done',bytes=tail)
        elif method=='ping':
            respond(identity,{})
        else:
            respond(identity,error={'code':-32601,'message':'Method not found'})
finally:
    emit('stop')

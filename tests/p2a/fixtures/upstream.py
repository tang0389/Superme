"""Project-owned real FastMCP stdio/HTTP fixture. Never contacts providers."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4


def boot_phase(event):
    if __name__ == '__main__':
        # Fixture-owned output target, already supplied for normal lifecycle
        # events. Only a fixed phase, PID and clock are added before SDK import.
        with Path(sys.argv[1]).open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'event': event, 'pid': os.getpid(),
                                     'monotonic_ns': time.monotonic_ns()}) + '\n')


boot_phase('bootstrap')
from fastmcp import FastMCP
from mcp.types import CallToolResult, ImageContent, ResourceLink, TextContent
boot_phase('dependencies_imported')


def build(events: Path, control: Path):
    settings = json.loads(control.read_text())
    instance = str(uuid4())
    def emit(event, **values):
        with events.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'event':event,'pid':os.getpid(),'instance':instance,
                                     'monotonic_ns':time.monotonic_ns(),**values})+'\n')
    @asynccontextmanager
    async def lifespan(_):
        emit('start', secrets={name:bool(os.getenv(name)) for name in
            ('OPENAI_API_KEY','ANTHROPIC_API_KEY','AWS_SECRET_ACCESS_KEY','P2A_TOKEN')},
            paths={key:os.getenv(key) for key in ('TMPDIR','XDG_CACHE_HOME','PYTHONPYCACHEPREFIX')})
        if settings.get('spawn_helper', False):
            # Deliberately outlive the MCP parent, with no inherited protocol
            # pipes. Subergar owns reclamation of this ordinary descendant.
            helper=subprocess.Popen([sys.executable,str(Path(__file__).with_name('helper.py')),str(events)],
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            emit('helper',helper_pid=helper.pid)
            for _ in range(50):
                if any(item.get('event')=='helper_ready' and item.get('pid')==helper.pid
                       for item in map(json.loads,events.read_text().splitlines())):
                    break
                await asyncio.sleep(.02)
            else:
                raise RuntimeError('Owned helper fixture did not become ready')
        await asyncio.sleep(settings['init_delay'])
        if settings['fail_start']:
            raise RuntimeError('UPSTREAM_EXCEPTION_SECRET_SENTINEL')
        try:
            yield
        finally:
            emit('stop')
    app = FastMCP('P2a independent fixture', lifespan=lifespan, strict_input_validation=True)
    @app.tool(description=f"Echo fixture revision {settings['revision']}")
    async def echo(message: str, delay: float = 0) -> dict[str,str]:
        emit('call', tool='echo', message=message)
        await asyncio.sleep(delay)
        return {'message':message,'instance':instance}
    @app.tool
    async def mixed() -> CallToolResult:
        emit('call', tool='mixed')
        return CallToolResult(content=[
            TextContent(type='text', text='<b>literal upstream text</b>'),
            ImageContent(type='image', data='iVBORw0KGgo=', mime_type='image/png'),
            ResourceLink(type='resource_link', name='fixture', uri='https://example.invalid/fixture',
                         description='Fixture resource')], structured_content={'source':'fixture'})
    @app.tool
    async def logical_error() -> CallToolResult:
        emit('call', tool='logical_error')
        return CallToolResult(content=[TextContent(type='text', text='Controlled business refusal')],
                              structured_content={'reason':'fixture'}, is_error=True)
    @app.tool
    async def fail() -> dict:
        emit('call', tool='fail')
        raise RuntimeError('UPSTREAM_EXCEPTION_SECRET_SENTINEL')
    return app


if __name__ == '__main__':
    build(Path(sys.argv[1]),Path(sys.argv[2])).run(transport='stdio', show_banner=False)

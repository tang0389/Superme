"""Return legal schemas and a short pathological value without local validation."""
from __future__ import annotations

from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import sys

from fastmcp import FastMCP
from fastmcp.tools import Tool, ToolResult
from mcp.types import TextContent


def build(direction,events):
    def emit(event):
        with events.open('a',encoding='utf-8') as stream:
            stream.write(json.dumps({'event':event,'pid':os.getpid()})+'\n')
    @asynccontextmanager
    async def lifespan(_):
        emit('start')
        try:
            yield
        finally:
            emit('stop')
    app=FastMCP('Independent bounded-schema fixture',lifespan=lifespan,
                strict_input_validation=False,dereference_schemas=False)
    simple={'type':'object','properties':{'value':{'type':'string'}},'required':['value']}
    pathological={'type':'object','properties':{'value':{'type':'string','pattern':'^(a+)+$'}},'required':['value']}
    class ProbeTool(Tool):
        async def run(self,arguments):
            emit('call')
            value='a'*29+'!' if direction=='output' else 'safe'
            return ToolResult(content=[TextContent(type='text',text='Synthetic schema probe')],
                              structured_content={'value':value})
    app.add_tool(ProbeTool(name='schema_probe',description='Synthetic bounded schema check',
        parameters=pathological if direction=='input' else simple,
        output_schema=pathological if direction=='output' else simple))
    return app


if __name__=='__main__':
    build(sys.argv[1],Path(sys.argv[2])).run(transport='stdio',show_banner=False)

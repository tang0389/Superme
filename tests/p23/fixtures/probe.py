"""P23 project-owned stdio MCP probe: records the working directory and bytecode prefix it was started with, then serves one tool."""
import json, os, sys  # noqa: E401

open(sys.argv[1], 'w').write(json.dumps({'cwd': os.getcwd(), 'prefix': sys.pycache_prefix}))
from fastmcp import FastMCP  # noqa: E402  imported after the report: its bytecode goes under the prefix

app = FastMCP('P23 probe')
app.tool(lambda: 'pong', name='ping', description='Answer pong.')

if __name__ == '__main__':
    app.run(transport='stdio', show_banner=False)

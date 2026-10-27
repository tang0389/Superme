"""An ordinary owned MCP descendant, intentionally independent of stdio pipes."""
import json
import os
from pathlib import Path
import sys
import time

path=Path(sys.argv[1]).resolve()
assert path.is_relative_to(Path('/Users/me/Desktop/workspace/Subergar'))
with path.open('a',encoding='utf-8') as stream:
    stream.write(json.dumps({'event':'helper_ready','pid':os.getpid(),'parent_pid':os.getppid(),
                             'monotonic_ns':time.monotonic_ns()})+'\n')
time.sleep(120)

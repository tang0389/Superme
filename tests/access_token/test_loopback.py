"""Loopback (real library execution): fastmcp over real TCP reaches /mcp with `Client(url, auth=token)` and is refused without it."""
from __future__ import annotations

import asyncio
import os

import pytest

from .conftest import serve

pytestmark = [pytest.mark.loopback, pytest.mark.skipif(os.environ.get('SUPERME_LOOPBACK') != '1',
              reason='real loopback TCP: run in the user terminal with SUPERME_LOOPBACK=1')]

async def test_fastmcp_client_lists_tools_with_the_token_and_is_refused_without(app_factory, data_dir):
    from fastmcp import Client
    app = app_factory(data_dir)
    async with serve(app) as url:
        async with Client(f'{url}/mcp', auth=app.state.runtime.client_tokens.create('generic')) as gateway:
            assert {tool.name for tool in await gateway.list_tools()} >= {'memory_remember', 'memory_recall'}
        with pytest.raises(Exception) as caught:
            async with asyncio.timeout(30):
                async with Client(f'{url}/mcp') as gateway:
                    await gateway.list_tools()
        assert not isinstance(caught.value, TimeoutError), 'the unauthenticated client must be refused, not stalled'

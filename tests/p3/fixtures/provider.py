"""Protocol simulation: an in-process model provider. Never a real provider, never a real network."""
from __future__ import annotations

import asyncio
import json

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import RedirectResponse, StreamingResponse

RECORDED = ('authorization', 'x-api-key', 'x-static', 'content-type', 'cookie', 'host')
# Compact JSON so a gateway that returns the body verbatim can be checked byte for byte.
EMBEDDING = (b'{"object":"list","data":[{"object":"embedding","index":0,"embedding":[0.1,-0.25,1e-05]}],'
             b'"model":"fixture-embed","usage":{"prompt_tokens":3,"total_tokens":3}}')
RERANK = b'{"model":"fixture-rerank","results":[{"index":1,"relevance_score":0.93},{"index":0,"relevance_score":0.07}]}'
DECISION = (b'{"id":"chatcmpl-fixture","object":"chat.completion","choices":[{"index":0,"message":{"role":"assistant",'
            b'"content":"{\\"decision\\":\\"keep\\",\\"confidence\\":0.8}"},"finish_reason":"stop"}]}')
SSE = ('data: {"choices":[{"delta":{"content":"he"}}]}\n\n'
       'data: {"choices":[{"delta":{"content":"llo"}}]}\n\ndata: [DONE]\n\n')

class Provider:
    """Records every request; `auth` is None, ('bearer', secret) or ('header', name, secret)."""
    def __init__(self):
        self.requests, self.auth, self.delay, self.big = [], None, 0.0, 4096
        self.app = build(self)

    def authorized(self, request):
        if self.auth is None:
            return True
        header, expected = ('authorization', f'Bearer {self.auth[1]}') if self.auth[0] == 'bearer' else (self.auth[1], self.auth[2])
        return request.headers.get(header) == expected

def build(provider):
    app = FastAPI()
    async def gate(request: Request):
        entry = {'method': request.method, 'path': request.url.path, 'query': dict(request.query_params),
                 'headers': {k: v for k, v in request.headers.items() if k in RECORDED}, 'body': await request.body()}
        provider.requests.append(entry)
        if not provider.authorized(request):
            raise HTTPException(401, 'unauthorized')
        return entry
    def reply(entry, raw, status=200, media='application/json'):
        entry['response'] = raw
        return Response(content=raw, status_code=status, media_type=media)
    @app.post('/v1/embeddings')
    async def embeddings(entry=Depends(gate)):
        return reply(entry, EMBEDDING)
    @app.post('/v1/rerank')
    async def rerank(entry=Depends(gate)):
        return reply(entry, RERANK)
    @app.post('/v1/chat/completions')
    async def chat(entry=Depends(gate)):
        if json.loads(entry['body'] or b'{}').get('stream') is not True:
            return reply(entry, DECISION)
        entry['response'] = SSE.encode()
        async def lines():
            for part in SSE.split('\n\n')[:-1]:
                yield part + '\n\n'
        return StreamingResponse(lines(), media_type='text/event-stream')
    @app.get('/v1/models')
    async def models(entry=Depends(gate)):
        return reply(entry, b'{"object":"list","data":[{"id":"fixture-model"}]}')
    @app.api_route('/echo', methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE'])
    async def echo(entry=Depends(gate)):
        payload = {key: entry[key] for key in ('method', 'path', 'query', 'headers')} | {'body': entry['body'].decode()}
        return reply(entry, json.dumps(payload, ensure_ascii=False).encode())
    @app.api_route('/status/{code}', methods=['GET', 'POST'])
    async def status(code: int, entry=Depends(gate)):
        return reply(entry, json.dumps({'status': code, 'detail': 'UPSTREAM_BODY_SENTINEL'}).encode(), code)
    @app.api_route('/redirect', methods=['GET', 'POST'])
    async def redirect(entry=Depends(gate)):
        return RedirectResponse('/echo', status_code=307)
    @app.post('/slow')
    async def slow(entry=Depends(gate)):
        await asyncio.sleep(provider.delay)
        return reply(entry, b'{"slow":true}')
    @app.post('/big')
    async def big(entry=Depends(gate)):
        return reply(entry, b'x' * provider.big, media='text/plain')
    return app

"""P9 (user 2026-11-03): an API endpoint without an input schema is offered to agents with one built from its sample."""
from __future__ import annotations

from superme.interfaces.mcp import EndpointTool

SAMPLE = {'query': 'What is Superme?', 'contexts': [{'text': 'Superme is a local MCP hub.'}], 'top_k': 2}


def test_endpoint_tool_takes_its_parameters_and_an_example_from_the_sample():
    endpoint = {'gateway_name': 'cloudflare_rerank', 'name': 'rerank', 'method': 'POST', 'path': '/run/@cf/baai/bge-reranker-base',
                'description': '', 'input_schema': None, 'sample': SAMPLE}
    tool = EndpointTool(None, {'id': 'connection'}, endpoint)
    assert tool.parameters == {'type': 'object', 'required': ['query', 'contexts', 'top_k'], 'properties': {
        'query': {'type': 'string'}, 'top_k': {'type': 'integer'},
        'contexts': {'type': 'array', 'items': {'type': 'object', 'properties': {'text': {'type': 'string'}}}}}}
    assert 'Example arguments: {"query": "What is Superme?"' in tool.description
    own = EndpointTool(None, {'id': 'connection'}, {**endpoint, 'input_schema': {'type': 'object', 'properties': {}}})
    assert own.parameters == {'type': 'object', 'properties': {}}  # a schema the user wrote wins

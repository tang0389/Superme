"""Contract §2-§4: register -> explicit test -> schema from the signature -> first success enables -> the /mcp gateway runs the function."""
from __future__ import annotations

import json
import platform
import sys

from .conftest import TOOLS, Gateway, add, config, failed, get, run_test, source, succeed

SHAPE = '''
from fractions import Fraction
from typing import Literal, Optional

async def shape(text: str, limit: Optional[int], width: int = 88, ratio: float = 0.5, strict: bool = False,
                mode: Literal['fast', 'safe'] = 'safe', tags: list[str] | None = None, options: dict = None,
                odd: Fraction = None, anything=None, **extra):
    """Docstring of the P10 schema fixture."""
    return {'text': text, 'limit': limit, 'width': width, 'ratio': ratio, 'strict': strict, 'mode': mode, 'tags': tags, 'extra': extra}
'''
PLAIN = '''
import datetime

def documented(n: int):
    """Adds one to n (P10 docstring fixture)."""
    return {'n': n + 1, 'when': datetime.date(2026, 11, 5)}

def bare():
    return None
'''
REJECTS = '''
def star(*args):
    return 'never'

def positional(a, /, b):
    return 'never'

def fine():
    return 'fine'
'''


def test_register_test_schema_first_success_enables_and_the_gateway_returns_the_result(start, sandbox):
    file = source(sandbox, 'shape.py', SHAPE)
    with start() as active:
        item = add(active, file, 'shape', 'p10 shape', 'Shapes text (P10 fixture).')
        gateway = Gateway(active)
        assert gateway.tools() == {}  # §2: not exposed before a successful test
        refused = active.put(f"{TOOLS}/{item['id']}/enabled", json={'expected_version': 1, 'enabled': True})
        assert refused.status_code == 409, refused.text  # §1: same rule as MCP, a Tool is enabled only after a test
        response = run_test(active, item)
        assert response.status_code == 200, response.text
        assert response.json()['tested'] is True and response.json()['enabled'] is True  # §3: the first success switches it on
        assert sys.executable in response.text and platform.python_version() in response.text  # §3: interpreter path and version
        name = gateway.named('Shapes text (P10 fixture).')  # §4: the user's description wins over the docstring
        schema = gateway.tools()[name]['inputSchema']
        props = schema['properties']
        assert schema['type'] == 'object' and set(schema.get('required', [])) == {'text'}  # Optional and defaulted ones may be left out
        assert {key: value.get('type') for key, value in props.items() if key != 'mode'} == {
            'text': 'string', 'limit': 'integer', 'width': 'integer', 'ratio': 'number', 'strict': 'boolean',
            'tags': 'array', 'options': 'object', 'odd': None, 'anything': None}  # unknown or missing annotation: any type
        assert props['mode']['enum'] == ['fast', 'safe']
        assert (props['width']['default'], props['ratio']['default'], props['strict']['default'], props['mode']['default']) == (88, .5, False, 'safe')
        assert schema.get('additionalProperties', True) is not False  # **extra accepts other keys
        error, text = gateway.call(name, {'text': 'hello', 'limit': 3, 'mode': 'fast', 'tags': ['a'], 'colour': 'blue'})
        assert not error, text
        assert json.loads(text) == {'text': 'hello', 'limit': 3, 'width': 88, 'ratio': .5, 'strict': False, 'mode': 'fast',
                                    'tags': ['a'], 'extra': {'colour': 'blue'}}  # async def works; a dict comes back as JSON text
    assert [path.name for path in file.parent.iterdir()] == ['shape.py']  # §2: test and call write nothing (no __pycache__) by the user's file


def test_description_falls_back_to_docstring_then_run_line_and_empty_interpreter_is_superme_python(start, sandbox):
    file = source(sandbox, 'plain.py', PLAIN)
    with start() as active:
        documented = add(active, file, 'documented', 'p10 documented', interpreter='')
        response = run_test(active, documented)
        assert response.status_code == 200, response.text
        assert platform.python_version() in response.text  # §2: empty interpreter = Superme's own Python 3.12
        succeed(active, add(active, file, 'bare', 'p10 bare'))
        gateway = Gateway(active)
        first = gateway.named('Adds one to n (P10 docstring fixture).')
        second = gateway.named('Runs bare() from plain.py')
        error, text = gateway.call(first, {'n': 41})
        assert not error and json.loads(text) == {'n': 42, 'when': '2026-11-05'}, text  # what JSON cannot hold goes through str()
        assert gateway.call(second) == (False, '')  # None -> empty text


def test_invalid_fields_are_rejected_and_failed_tests_keep_the_tool_hidden(start, sandbox):
    file = source(sandbox, 'rejects.py', REJECTS)
    notes = source(sandbox, 'notes.txt', 'not python')
    with start() as active:
        for bad in ({'file': 'rejects.py'}, {'file': str(notes)}, {'file': str(sandbox / 'fixture/absent.py')},
                    {'function': 'not-an-identifier'}, {'interpreter': 'python3'}, {'env': {'BAD NAME': 'x'}}):
            response = active.post(TOOLS, json={'name': 'p10 bad', 'config': {**config(file, 'fine'), **bad}})
            assert response.status_code == 422, (bad, response.text)
        for name in ('', 'n' * 81):
            assert active.post(TOOLS, json={'name': name, 'config': config(file, 'fine')}).status_code == 422, name
        assert active.get(TOOLS).json()['items'] == []
        for function in ('star', 'positional'):
            value, _ = failed(active, add(active, file, function, f'p10 {function}'))
            assert value['last_error']['code'] == 'tool_unsupported_signature' and value['enabled'] is False
        moved = add(active, source(sandbox, 'moved.py', "def fine():\n    return 'fine'\n"), 'fine', 'p10 moved')
        (sandbox / 'fixture/moved.py').unlink()  # §2: a file moved away after saving fails the test
        others = [add(active, file, 'absent', 'p10 absent'), moved,
                  add(active, file, 'fine', 'p10 interpreter', interpreter=str(sandbox / 'no-python/bin/python')),
                  add(active, source(sandbox, 'importing.py', "raise RuntimeError('at import')\n\ndef fine():\n    return 1\n"), 'fine', 'p10 import')]
        errors = [failed(active, item)[0]['last_error'] for item in others]
        assert len({(error['code'], error['message']) for error in errors}) == 4, errors  # one fixed error per cause
        assert 'tool_unsupported_signature' not in {error['code'] for error in errors}
        assert Gateway(active).tools() == {} and not any(item['enabled'] for item in active.get(TOOLS).json()['items'])
        stale = active.patch(f"{TOOLS}/{moved['id']}", json={'expected_version': 1, 'name': 'p10 stale'})
        assert stale.status_code == 409, stale.text  # §1: version conflict as for MCP
        assert get(active, moved)['name'] == 'p10 moved'

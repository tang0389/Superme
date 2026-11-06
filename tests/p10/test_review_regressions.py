"""P10 review regressions (supervisor): one test per accepted finding."""
from __future__ import annotations

from .conftest import Gateway, add, source, succeed

# The fixture spells the characters as escapes, so a lone surrogate can be written to disk.
SEPARATORS = r'''
def separated() -> str:
    """Line separated\ud800 docstring."""
    return "one two\u0085three\ud800"
'''


def test_line_separator_characters_survive_test_and_call(start, sandbox):
    """§4 str to text: U+2028 / U+2029 / U+0085 or a lone surrogate in a result or docstring must not break the test, the list or the call."""
    file = source(sandbox, 'separated.py', SEPARATORS)
    with start() as active:
        item = succeed(active, add(active, file, 'separated', 'Separated'))
        assert item['tool']['description'] == 'Line separated? docstring.'  # a lone surrogate becomes '?'
        assert active.get('/api/v1/tools').status_code == 200
        assert Gateway(active).call(item['tool']['gateway_name']) == (False, 'one two\u0085three?')


def test_a_credential_referenced_by_a_tool_cannot_be_deleted(start, sandbox):
    """§2 env rules as for MCP: a stored credential a Tool refers to is kept (409) until the reference is gone."""
    file = source(sandbox, 'plain.py', 'def plain() -> str:\n    return "ok"\n')
    with start() as active:
        credential = active.post('/api/v1/credentials', json={'name': 'Formatter key', 'secret': 'p10-regression-secret'}).json()
        add(active, file, 'plain', 'Plain', env={'API_KEY': {'credential': credential['id']}})
        response = active.delete(f"/api/v1/credentials/{credential['id']}")
        assert response.status_code == 409 and response.json()['error']['code'] == 'credential_in_use', response.text

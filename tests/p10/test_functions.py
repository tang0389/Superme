"""User 2026-11-05 (contract §5 addendum): the add form lists a file's public top-level functions without running the file."""
from __future__ import annotations

from .conftest import source


def test_functions_of_a_file_are_listed_without_running_it(start, sandbox):
    marker = sandbox / 'ran.txt'
    file = source(sandbox, 'many.py', f'open({str(marker)!r}, "w").write("ran")\n\n'
                  'def first(a: int) -> int:\n    """Adds one.\n\n    More text."""\n    return a + 1\n\n'
                  'async def second():\n    return 2\n\ndef _private():\n    pass\n\nclass Helper:\n    def method(self):\n        pass\n')
    broken = source(sandbox, 'broken.py', 'def (:\n')
    with start() as active:
        listed = active.post('/api/v1/tools/functions', json={'file': str(file)})
        assert listed.status_code == 200 and listed.json() == {'functions': [{'name': 'first', 'doc': 'Adds one.'}, {'name': 'second', 'doc': ''}]}
        assert not marker.exists()  # read, never imported
        assert active.post('/api/v1/tools/functions', json={'file': str(broken)}).json() == {'functions': []}
        for bad in ('relative.py', str(sandbox / 'missing.py'), str(sandbox)):
            assert active.post('/api/v1/tools/functions', json={'file': bad}).status_code == 422

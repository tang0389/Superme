"""Contract §4: the only testable point of "UI language" is the source itself. The Web UI sources, both window pages, the window's
Rust side, the export builder and the MCP tool descriptions carry no CJK literal, and both HTML pages declare lang="en"."""
from __future__ import annotations

import re

from .conftest import TREE, cjk_hits

LISTED = ('frontend/index.html', 'desktop/macos/ui/index.html', 'desktop/macos/src-tauri/src/lib.rs',
          'src/subergar/core/onboarding.py', 'src/subergar/interfaces/mcp.py')
TEXT = {'.ts', '.tsx', '.css', '.html', '.json', '.svg', '.md', '.txt'}
LANG = re.compile(r'<html\b[^>]*\blang="en"')

def test_ui_sources_contain_no_cjk_and_both_pages_declare_english():
    files = [TREE / relative for relative in LISTED] + sorted(path for path in (TREE / 'frontend/src').rglob('*') if path.is_file() and path.suffix in TEXT)
    assert all(path.is_file() for path in files), [str(path) for path in files if not path.is_file()]
    assert len(files) > len(LISTED), 'frontend/src must contribute files'
    offenders = []
    for path in files:
        for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
            hits = cjk_hits(line)
            if hits:
                offenders.append(f'{path.relative_to(TREE)}:{number}: {" ".join(hits)[:100]}')
    assert offenders == [], '\n'.join(offenders)
    for relative in LISTED[:2]:
        text = (TREE / relative).read_text(encoding='utf-8')
        assert LANG.search(text), (relative, text[:200])
        assert re.search(r'<title>\s*Subergar\s*</title>', text), relative  # §3: the title stays Subergar

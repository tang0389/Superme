"""Opt-in observer for this directory's isolated, project-owned probes."""
import os
from pathlib import Path
import sys


def observer(root):
    if os.environ.get('SUBERGAR_P2A_DIAGNOSTICS') != '1':
        return None
    source = Path(__file__).resolve().parents[1]
    assert source.is_relative_to(Path('/Users/me/Desktop/workspace/Subergar'))
    sys.path.insert(0, str(source))
    from diagnostics import probe_recorder
    return probe_recorder(root)

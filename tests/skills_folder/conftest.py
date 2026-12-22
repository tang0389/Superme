"""Fixtures: the sandbox and app factory (require_token=False, the runner's null keyring, no TCP), with a data dir whose path holds
a space so every quoted path and link target is exercised."""
from __future__ import annotations

import pytest

from client_exports.conftest import app_factory, sandbox  # noqa: F401
from .helpers import BASE

@pytest.fixture
def data_dir(sandbox):
    return sandbox / 'Superme data'

@pytest.fixture
def client(app_factory, data_dir):
    from fastapi.testclient import TestClient
    with TestClient(app_factory(data_dir), base_url=BASE, raise_server_exceptions=False) as active:
        yield active

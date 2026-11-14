from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path
from uuid import UUID

from .fixtures import BODY

BASE = '/api/v1/skills'
FIELDS = {'id','type','name','description','enabled','capabilities','credential_ref','version','status','created_at','updated_at',
          'skill_name','source_path','frontmatter','file_count','byte_count','imported_at','icon','collection','origin','commit'}  # v0.24.1: origin; commit

def request_id(response):
    value = response.headers['X-Request-ID']
    assert str(UUID(value)) == value
    return value

def error(response, status, code=None, forbidden=()):
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {'error'} and set(body['error']) == {'code','message','request_id'}
    assert body['error']['request_id'] == request_id(response)
    assert isinstance(body['error']['message'], str) and 0 < len(body['error']['message']) <= 240
    assert isinstance(body['error']['code'], str) and body['error']['code']
    assert code is None or body['error']['code'] == code, body
    for marker in (BODY, *forbidden):
        assert marker not in response.text, marker
    return body

def stamp(value):
    assert datetime.fromisoformat(value.replace('Z','+00:00')).utcoffset() == timedelta(0)
    return value

def tree(root):
    """Relative path -> bytes for every regular file (symlinks followed), so a copy compares byte for byte."""
    root = Path(root)
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob('*')) if p.is_file()}

def skill(value, version=None):
    assert set(value) == FIELDS and str(UUID(value['id'])) == value['id']
    assert value['type'] == 'skill' and value['capabilities'] == [] and value['credential_ref'] is None
    assert type(value['version']) is int and value['version'] > 0 and (version is None or value['version'] == version)
    assert type(value['enabled']) is bool and value['status'] == ('ready' if value['enabled'] else 'stopped'), value
    assert isinstance(value['frontmatter'], dict) and value['name'] == value['skill_name'] == value['frontmatter']['name']
    assert value['description'] == value['frontmatter']['description'][:500]
    assert type(value['file_count']) is int and value['file_count'] >= 1 and type(value['byte_count']) is int and value['byte_count'] > 0
    assert isinstance(value['source_path'], str) and Path(value['source_path']).is_absolute()
    stamp(value['created_at']); stamp(value['updated_at']); stamp(value['imported_at'])
    assert BODY not in json.dumps(value)
    return value

def copy_of(data_dir, item):
    return Path(data_dir) / 'skills' / item['id'] / item['skill_name']

def imported(client, data_dir, source, **expect):
    """POST a source directory; verify the DTO and the byte-identical copy under data/skills/<id>/<name>/."""
    response = client.post(BASE, json={'path': str(source)})
    assert response.status_code == 201, response.text
    request_id(response)
    item = skill(response.json(), 1)
    files = tree(source)
    assert item['enabled'] is False and item['status'] == 'stopped' and item['source_path'] == str(source) and item['skill_name'] == Path(source).name
    assert item['file_count'] == len(files) and item['byte_count'] == sum(map(len, files.values()))
    copy = copy_of(data_dir, item)
    assert tree(copy) == files and not any(p.is_symlink() for p in copy.rglob('*'))
    assert all(item[key] == value for key, value in expect.items()), item
    return item

def get(client, item):
    response = client.get(f"{BASE}/{item['id']}")
    assert response.status_code == 200, response.text
    return skill(response.json())

def listed(client, path=BASE):
    response = client.get(path)
    assert response.status_code == 200, response.text
    return sorted((skill(value) for value in response.json()['items']), key=lambda value: value['name'])

def content(client, item):
    response = client.get(f"{BASE}/{item['id']}/content")
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {'skill_md'} and isinstance(body['skill_md'], str)
    return body['skill_md']

def write(client, item, operation, payload=None):
    method = client.post if operation == 'reimport' else client.put
    response = method(f"{BASE}/{item['id']}/{operation}", json={'expected_version': item['version'], **(payload or {})})
    assert response.status_code == 200, response.text
    value = skill(response.json(), item['version'] + 1)
    assert value['id'] == item['id'] and value['created_at'] == item['created_at']
    return value

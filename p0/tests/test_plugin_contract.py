"""Static single-package and reference checks; never install a real client."""
from __future__ import annotations

import json
from pathlib import Path
import re
from urllib.parse import urlparse

import pytest

from conftest import REPOSITORY


PLUGIN = REPOSITORY / "p0" / "plugin"


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def test_single_plugin_has_manifest_mcp_and_valid_skill_structure():
    manifest = json.loads((PLUGIN / "plugin.json").read_text())
    mcp = json.loads((PLUGIN / "mcp.json").read_text())
    assert isinstance(manifest, dict) and manifest.get("name")
    assert isinstance(mcp, dict)
    skills = sorted((PLUGIN / "skills").glob("*/SKILL.md"))
    assert skills, "The single package must contain at least one Agent Skill"
    for skill in skills:
        source = skill.read_text()
        assert source.startswith("---\n")
        parts = source.split("---", 2)
        assert len(parts) == 3 and parts[2].strip()
        frontmatter = parts[1]
        name = re.search(r"^name:\s*['\"]?([^\n'\"]+)['\"]?\s*$", frontmatter, re.MULTILINE)
        description = re.search(r"^description:\s*\S.+$", frontmatter, re.MULTILINE)
        assert name and name.group(1).strip() == skill.parent.name
        assert re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", skill.parent.name)
        assert len(skill.parent.name) <= 64 and description
    endpoints = [urlparse(value) for value in strings(mcp) if value.startswith(("http://", "https://"))]
    assert endpoints, "MCP must reference the local gateway address"
    for endpoint in endpoints:
        assert endpoint.hostname in {"localhost", "127.0.0.1", "::1"}
        assert endpoint.path.rstrip("/") == "/mcp"


def test_manifest_references_stay_in_one_package_and_resolve():
    referenced_mcp = False
    for manifest_path in PLUGIN.rglob("*.json"):
        payload = json.loads(manifest_path.read_text())
        for value in strings(payload):
            if urlparse(value).scheme or "${" in value:
                continue
            looks_like_reference = value.startswith(("./", "../", "skills/")) or value.endswith((".json", "SKILL.md"))
            if not looks_like_reference:
                continue
            reference = (PLUGIN / value).resolve()
            assert reference.is_relative_to(PLUGIN.resolve()), f"Package escape: {manifest_path}: {value}"
            assert reference.exists(), f"Missing package reference: {manifest_path}: {value}"
            referenced_mcp |= reference == (PLUGIN / "mcp.json").resolve()
    assert referenced_mcp, "The package manifest must reference its included mcp.json"


def test_package_contains_no_private_paths_keys_or_bundled_environment():
    assert PLUGIN.is_dir(), "The single plugin package must exist"
    forbidden_directories = {".venv", "venv", "node_modules", "site-packages", "__pycache__"}
    for path in PLUGIN.rglob("*"):
        assert path.resolve().is_relative_to(PLUGIN.resolve()), f"Symlink leaves package: {path}"
        assert path.name not in forbidden_directories
        if not path.is_file():
            continue
        assert path.suffix.lower() not in {".so", ".dylib", ".exe", ".pyc"}
        content = path.read_text()
        assert "/Users/" not in content and "/home/" not in content
        assert not re.search(r"\bsk-[A-Za-z0-9_-]{16,}", content)
        if path.suffix == ".json":
            payload = json.loads(content)
            for value in strings(payload):
                assert not Path(value).is_absolute(), f"Absolute package configuration path: {path}"

"""Offline schema and package checks; this does not load a real agent client.

Pass a workspace-local schema directory containing the canonical Agent Plugins
1.0.0 plugin.schema.json and mcp.schema.json files.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator
import yaml


def validate_plugin(plugin_dir: Path, schema_dir: Path) -> dict:
    plugin_dir = plugin_dir.resolve(strict=True)
    checked_files = []
    for item in plugin_dir.rglob("*"):
        if not item.resolve().is_relative_to(plugin_dir):
            raise ValueError(f"Package path escapes plugin root: {item.name}")
        if item.is_file():
            checked_files.append(str(item.relative_to(plugin_dir)))

    def document(relative):
        return json.loads((plugin_dir / relative).read_text(encoding="utf-8"))

    portable = document("plugin.json")
    mcp = document("mcp.json")
    for name, data in [("plugin", portable), ("mcp", mcp)]:
        schema = json.loads((schema_dir / f"{name}.schema.json").read_text(encoding="utf-8"))
        expected_id = f"https://agent-plugins.org/schemas/1.0.0/{name}.schema.json"
        if schema.get("$id") != expected_id or data.get("$schema") != expected_id:
            raise ValueError("Schema version or identity mismatch")
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(data)

    # These are semantic fixture checks beyond the portable JSON Schemas.
    servers = mcp["mcpServers"]
    if set(servers) != {"subergar-p0"}:
        raise ValueError("Expected one Subergar P0 connection")
    server = servers["subergar-p0"]
    parsed = urlsplit(server["url"])
    if (
        parsed.scheme != "http" or parsed.hostname != "127.0.0.1"
        or parsed.port != 8765 or parsed.path != "/mcp"
        or parsed.username is not None or parsed.password is not None
        or parsed.fragment or parsed.query or set(server) != {"type", "url"}
        or server["type"] != "streamable-http"
    ):
        raise ValueError("Portable connection must target the local P0 HTTP endpoint")

    # Claude's native manifest uses 'http', while the portable schema requires
    # 'streamable-http'. Both declarations stay in this one package.
    claude = document(".claude-plugin/plugin.json")
    for key in ["name", "version", "description"]:
        if claude.get(key) != portable.get(key):
            raise ValueError("Compatibility identity differs from portable manifest")
    if claude.get("mcpServers") != {
        "subergar-p0": {"type": "http", "url": server["url"]}
    }:
        raise ValueError("Claude compatibility connection differs from portable endpoint")

    skills = []
    for skill_path in sorted((plugin_dir / "skills").glob("*/SKILL.md")):
        text = skill_path.read_text(encoding="utf-8")
        frontmatter = re.match(r"\A---\n(.*?)\n---\n(.+)\Z", text, re.S)
        if not frontmatter:
            raise ValueError("Skill requires YAML frontmatter and instructions")
        metadata = yaml.safe_load(frontmatter[1])
        name = metadata.get("name")
        if (
            not isinstance(name, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name)
            or len(name) > 64 or name != skill_path.parent.name
            or not isinstance(metadata.get("description"), str)
            or not 1 <= len(metadata["description"]) <= 1024
            or not frontmatter[2].strip()
        ):
            raise ValueError("Invalid Agent Skills metadata")
        skills.append(name)
    if not skills:
        raise ValueError("At least one shared skill is required")
    return {
        "evidence": "portable JSON Schema validation and static package checks only",
        "schemas": "Agent Plugins 1.0.0",
        "files": sorted(checked_files),
        "shared_skills": skills,
        "same_loopback_endpoint": server["url"],
        "claude_metadata": "static shape and consistency checks; no native application execution",
        "real_application_loading": "not attempted",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plugin-dir", type=Path, default=Path(__file__).resolve().parents[1] / "plugin")
    parser.add_argument("--schema-dir", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(validate_plugin(args.plugin_dir, args.schema_dir), indent=2))


if __name__ == "__main__":
    main()

"""Export-only client onboarding: bundles and snippets built in memory; nothing is written to user directories."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import zipfile

from superme import __version__

DESCRIPTION = "Superme local capability hub: MCP tools, API endpoints, skills and memory from one local gateway."
ICON = Path(__file__).with_name("assets") / "icon.png"  # 256 px copy of the app icon, shown by Claude Desktop and ChatGPT

BRIDGE_MJS = r'''#!/usr/bin/env node
// Superme stdio bridge: forwards newline-delimited JSON-RPC from stdin to the local
// Streamable HTTP endpoint given as the first argument; the local access token comes from the
// SUPERME_TOKEN environment variable (never an argument: other accounts can list arguments).
import { createInterface } from "node:readline";

const url = process.argv[2];
const token = process.env.SUPERME_TOKEN || "";
if (!url) {
  process.stderr.write("usage: SUPERME_TOKEN=<token> bridge.mjs <mcp_url>\n");
  process.exit(2);
}
const auth = token ? { authorization: `Bearer ${token}` } : {};
let protocolVersion = null;
let sessionId = null;
const write = (message) => process.stdout.write(JSON.stringify(message) + "\n");
const isRequest = (message) => Array.isArray(message)
  ? message.some((item) => item && item.id !== undefined && item.id !== null)
  : Boolean(message && message.id !== undefined && message.id !== null && message.method !== undefined);
const fail = (message, text) => {
  const ids = Array.isArray(message) ? message.map((item) => item && item.id) : [message.id];
  for (const id of ids) if (id !== undefined && id !== null) write({ jsonrpc: "2.0", id, error: { code: -32000, message: text } });
};
function emit(parsed) {
  for (const item of Array.isArray(parsed) ? parsed : [parsed]) {
    if (item && item.result && typeof item.result.protocolVersion === "string") protocolVersion = item.result.protocolVersion;
    write(item);
  }
}
async function readEvents(response) {
  const decoder = new TextDecoder();
  let buffer = "";
  const flush = (block) => {
    const data = block.split(/\r?\n/).filter((line) => line.startsWith("data:")).map((line) => line.slice(5).trimStart()).join("\n");
    if (data) emit(JSON.parse(data));
  };
  for await (const chunk of response.body) {
    buffer += decoder.decode(chunk, { stream: true });
    let index;
    while ((index = buffer.search(/\r?\n\r?\n/)) >= 0) {
      const block = buffer.slice(0, index);
      buffer = buffer.slice(index).replace(/^\r?\n\r?\n/, "");
      flush(block);
    }
  }
  if (buffer.trim()) flush(buffer);
}
let opening = null;  // the client's own initialize, replayed when the hub has lost the session
async function post(message) {
  const headers = { "content-type": "application/json", accept: "application/json, text/event-stream", ...auth };
  if (protocolVersion) headers["mcp-protocol-version"] = protocolVersion;
  if (sessionId) headers["mcp-session-id"] = sessionId;
  const response = await fetch(url, { method: "POST", headers, body: JSON.stringify(message) });
  // Only a successful reply establishes a session: a refused opening request names a session the hub already discarded.
  const issued = response.headers.get("mcp-session-id");
  if (issued && response.ok) sessionId = issued;
  return response;
}
// A restarted hub, or one that closed a session idle for 30 minutes, answers 404: shake hands again with the client's own
// initialize (its reply is not passed on), so the request can be sent once more and the client never sees the gap.
async function reopen() {
  sessionId = null;
  const response = await post(opening);
  await response.arrayBuffer().catch(() => {});
  if (!response.ok || !sessionId) return false;
  await (await post({ jsonrpc: "2.0", method: "notifications/initialized" })).arrayBuffer().catch(() => {});
  return true;
}
async function forward(message) {
  // An initialize always opens a new session (clients may probe with another request first).
  const initialize = !Array.isArray(message) && Boolean(message) && message.method === "initialize";
  if (initialize) { sessionId = null; protocolVersion = null; opening = message; }
  let response;
  try {
    response = await post(message);
    if (response.status === 404 && sessionId && opening && !initialize) {
      await response.arrayBuffer().catch(() => {});
      if (await reopen()) response = await post(message);
    }
  } catch {
    if (isRequest(message)) fail(message, "Superme is not reachable.");
    return;
  }
  if (response.status === 404) sessionId = null;  // the session is gone; the client's next initialize opens a new one
  if (response.status === 202 || response.status === 204) return;
  if (!response.ok) {
    if (isRequest(message)) fail(message, "Superme returned HTTP " + response.status + ".");
    return;
  }
  const type = (response.headers.get("content-type") || "").toLowerCase();
  try {
    if (type.includes("text/event-stream")) await readEvents(response);
    else {
      const text = await response.text();
      if (text.trim()) emit(JSON.parse(text));
    }
  } catch {
    if (isRequest(message)) fail(message, "Superme sent an unreadable response.");
  }
}
const reader = createInterface({ input: process.stdin, crlfDelay: Infinity });
let chain = Promise.resolve();
reader.on("line", (line) => {
  if (!line.trim()) return;
  let message;
  try { message = JSON.parse(line); } catch { return; }
  chain = chain.then(() => forward(message));
});
async function close() {
  if (sessionId) {
    try { await fetch(url, { method: "DELETE", headers: { "mcp-session-id": sessionId, ...auth }, signal: AbortSignal.timeout(2000) }); } catch {}
  }
  // Pipe writes are asynchronous; let the last response drain before exiting.
  process.stdout.write("", () => process.exit(0));
}
reader.on("close", () => { chain.then(close, close); });
'''

CHATGPT_README = """Superme - ChatGPT desktop local plugin

1. Unzip this archive into your home directory (~). It provides ~/.agents/plugins/marketplace.json and
   ~/.codex/plugins/superme/. If ~/.agents/plugins/marketplace.json already exists, merge the "plugins"
   entry from this archive into it (source.path is relative to the home directory).
2. Restart the ChatGPT desktop app -> Plugins / Marketplace -> local marketplace "Superme" -> install superme.
3. Node 18+ must be installed (the plugin forwards stdio to the local {mcp_url} through server/bridge.mjs).
4. Keep the Superme backend running; when it is stopped the client sees a connection failure.
5. The local access token is embedded in .mcp.json (env). After rotating the token in Superme (delete
   config/token in the data directory and restart), export again.
6. To update, export again, unzip over the same location, reinstall superme in the ChatGPT desktop app, then
   start a new chat (and a new Codex CLI session).
Superme never writes to any client configuration.
"""
PLUGIN_DIR = ".codex/plugins/superme/"
MARKETPLACE_FILE = ".agents/plugins/marketplace.json"

SKILLS_README = """Superme - enabled skills

Copy each directory in this archive as a whole to:
  Claude Code: ~/.claude/skills/<directory name>/
  Codex:       ~/.codex/skills/<directory name>/
The directory name must stay unchanged (it equals the name in the SKILL.md header).
Superme never writes to any client configuration or skills directory for you.
"""


def mcp_url(host: str, port: int) -> str:
    return f"http://{'[' + host + ']' if ':' in host else host}:{port}/mcp"


def snippets(url: str, token: str) -> dict:
    bearer = f"Bearer {token}"
    return {
        "codex_toml": f'[mcp_servers.superme]\nurl = "{url}"\nhttp_headers = {{ Authorization = "{bearer}" }}',
        "codex_command": f"codex mcp add superme --url {url}  # then add the http_headers line from the snippet to ~/.codex/config.toml",
        "claude_code_command": f'claude mcp add --transport http --scope user superme {url} --header "Authorization: {bearer}"',
        "claude_code_mcp_json": json.dumps({"mcpServers": {"superme": {
            "type": "http", "url": url, "headers": {"Authorization": bearer}}}}, indent=2),
        # P9: the same three facts for any client that connects to an HTTP MCP server with a custom header.
        "generic_http": f"URL: {url}\nTransport: Streamable HTTP\nHeader: Authorization: {bearer}",
    }


def info(url: str, skills: list[tuple[str, Path]], token: str) -> dict:
    return {"mcp_url": url, "version": __version__, "node_required": True,
            "skills": [name for name, _ in skills], "snippets": snippets(url, token)}


def _manifest(url: str, token: str) -> dict:
    return {
        "manifest_version": "0.3", "name": "superme", "display_name": "Superme", "version": __version__,
        "description": DESCRIPTION, "author": {"name": "Superme"}, "icon": "icon.png",
        "server": {"type": "node", "entry_point": "server/bridge.mjs",
                   "mcp_config": {"command": "node", "args": ["${__dirname}/server/bridge.mjs", url],
                                  "env": {"SUPERME_TOKEN": token}}},
        "compatibility": {"platforms": ["darwin"], "runtimes": {"node": ">=18"}},
    }


def _plugin() -> dict:
    """P15: the Codex plugin format (`.codex-plugin/plugin.json`, no agent-plugins.org `$schema`). Codex reads a root plugin.json
    with that schema as an Agent Plugins v1 plugin and hides its MCP tools past 64,000 bytes of specs.
    Skills and MCP servers use Codex's default locations (skills/ when present, .mcp.json), so they are not declared."""
    return {"name": "superme", "version": __version__, "description": DESCRIPTION, "author": {"name": "Superme"},
            "interface": {
                "displayName": "Superme", "shortDescription": "Shared memory, library and tools from your local Superme",
                "developerName": "Superme", "category": "Productivity",
                "composerIcon": "./assets/icon.png", "logo": "./assets/icon.png"}}


def _mcp_json(url: str, token: str) -> dict:
    """P15: config.toml keys; the bridge path is relative to cwd "." (the installed plugin root), the token only in env (P8b)."""
    return {"mcpServers": {"superme": {"command": "node", "args": ["server/bridge.mjs", url], "cwd": ".",
                                       "env": {"SUPERME_TOKEN": token}}}}


def _marketplace() -> dict:
    return {"name": "superme-local", "interface": {"displayName": "Superme"},
            "plugins": [{"name": "superme", "source": {"source": "local", "path": "./" + PLUGIN_DIR.rstrip("/")},
                         "policy": {"installation": "AVAILABLE"}, "category": "Productivity"}]}


def _dump(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def _add_tree(archive: zipfile.ZipFile, prefix: str, directory: Path) -> None:
    for root, _, names in os.walk(directory):
        for name in sorted(names):
            path = Path(root) / name
            if path.is_file():
                archive.write(path, prefix + path.relative_to(directory).as_posix())


def _zip(build) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        build(archive)
    return buffer.getvalue()


def mcpb_bundle(url: str, token: str) -> bytes:
    def build(archive):
        archive.writestr("manifest.json", _dump(_manifest(url, token)))
        archive.writestr("icon.png", ICON.read_bytes())
        archive.writestr("server/bridge.mjs", BRIDGE_MJS)
    return _zip(build)


def chatgpt_bundle(url: str, skills: list[tuple[str, Path]], token: str) -> bytes:
    def build(archive):
        archive.writestr(MARKETPLACE_FILE, _dump(_marketplace()))
        # The root plugin.json (no schema) overwrites an earlier export's Agent Plugins manifest when unzipped over it.
        plugin = _dump(_plugin())
        archive.writestr(PLUGIN_DIR + "plugin.json", plugin)
        archive.writestr(PLUGIN_DIR + ".codex-plugin/plugin.json", plugin)
        archive.writestr(PLUGIN_DIR + "assets/icon.png", ICON.read_bytes())
        archive.writestr(PLUGIN_DIR + ".mcp.json", _dump(_mcp_json(url, token)))
        archive.writestr(PLUGIN_DIR + "server/bridge.mjs", BRIDGE_MJS)
        for name, directory in skills:
            _add_tree(archive, f"{PLUGIN_DIR}skills/{name}/", directory)
        archive.writestr("README.txt", CHATGPT_README.format(mcp_url=url))
    return _zip(build)


def skills_bundle(skills: list[tuple[str, Path]]) -> bytes:
    def build(archive):
        for name, directory in skills:
            _add_tree(archive, f"{name}/", directory)
        archive.writestr("README.txt", SKILLS_README)
    return _zip(build)

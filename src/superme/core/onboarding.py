"""Export-only client onboarding: bundles and snippets built in memory; nothing is written to user directories."""

from __future__ import annotations

import filecmp
import io
import json
import os
from pathlib import Path
import shlex
import shutil
from uuid import uuid4
import zipfile

from superme import __version__

DESCRIPTION = "Superme local capability hub: MCP tools, API endpoints, skills and memory from one local gateway."
ICON = Path(__file__).with_name("assets") / "icon.png"  # 256 px copy of the app icon, shown by Claude Desktop and ChatGPT

BRIDGE_MJS = r'''#!/usr/bin/env node
// Superme stdio bridge: forwards newline-delimited JSON-RPC from stdin to the local
// Streamable HTTP endpoint given as the first argument; this client's access token comes from the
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
  const used = sessionId;
  const headers = { "content-type": "application/json", accept: "application/json, text/event-stream", ...auth };
  if (protocolVersion) headers["mcp-protocol-version"] = protocolVersion;
  if (sessionId) headers["mcp-session-id"] = sessionId;
  const response = await fetch(url, { method: "POST", headers, body: JSON.stringify(message) });
  // Only a successful reply establishes a session: a refused opening request names a session the hub already discarded.
  const issued = response.headers.get("mcp-session-id");
  // Requests run side by side, so a late reply of an earlier session must not bring that session back.
  if (issued && response.ok && !used) sessionId = issued;
  return { response, used };
}
// A restarted hub, or one that closed a session idle for 30 minutes, answers 404: shake hands again with the client's own
// initialize (its reply is not passed on), so the request can be sent once more and the client never sees the gap.
async function reopen() {
  sessionId = null;
  const { response } = await post(opening);
  await response.arrayBuffer().catch(() => {});
  if (!response.ok || !sessionId) return false;
  await (await post({ jsonrpc: "2.0", method: "notifications/initialized" })).response.arrayBuffer().catch(() => {});
  return true;
}
let reopening = null;  // one new session for all the requests that found the old one gone
async function renewed(used) {
  if (!reopening && sessionId && sessionId !== used) return true;
  reopening = reopening || reopen().finally(() => { reopening = null; });
  return reopening;
}
async function forward(message) {
  // An initialize always opens a new session (clients may probe with another request first).
  const initialize = !Array.isArray(message) && Boolean(message) && message.method === "initialize";
  if (initialize) { sessionId = null; protocolVersion = null; opening = message; }
  let response, used;
  try {
    ({ response, used } = await post(message));
    if (response.status === 404 && used && opening && !initialize) {
      await response.arrayBuffer().catch(() => {});
      if (await renewed(used)) ({ response, used } = await post(message));
    }
  } catch {
    if (isRequest(message)) fail(message, "Superme is not reachable.");
    return;
  }
  if (response.status === 404 && sessionId === used) sessionId = null;  // the session is gone; the client's next initialize opens a new one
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
// Requests are forwarded side by side, so a slow call holds up neither the others nor its own cancellation; only the
// handshake is kept in order.
let handshake = Promise.resolve();
const running = new Set();
reader.on("line", (line) => {
  if (!line.trim()) return;
  let message;
  try { message = JSON.parse(line); } catch { return; }
  const method = message && message.method;
  const before = method === "initialize" ? Promise.allSettled([handshake, ...running]) : handshake;
  const work = before.then(() => forward(message)).catch(() => {});
  if (method === "initialize" || method === "notifications/initialized") handshake = work;
  running.add(work);
  work.then(() => running.delete(work));
});
async function close() {
  if (sessionId) {
    try { await fetch(url, { method: "DELETE", headers: { "mcp-session-id": sessionId, ...auth }, signal: AbortSignal.timeout(2000) }); } catch {}
  }
  // Pipe writes are asynchronous; let the last response drain before exiting.
  process.stdout.write("", () => process.exit(0));
}
reader.on("close", () => { Promise.allSettled([...running]).then(close); });
'''

CHATGPT_README = """Superme - ChatGPT desktop local plugin (the Codex CLI and IDE extension share it)

Before you unzip:
- If ~/.agents/plugins/marketplace.json already lists other plugins, use the second command in step 1 (it keeps
  your file) and merge the "plugins" entry from this archive's marketplace.json into it (source.path is relative
  to the home directory).
- Updating from an earlier export: delete the README.txt it put into your home directory, run rm -rf ~/.codex/plugins/superme/skills and
  rm -rf ~/.codex/plugins/cache/superme-local/superme/*/skills (the copy Codex installed) first, and delete
  Superme skills you copied into ~/.codex/skills/ earlier (they would be listed next to superme:<name> and stay
  after you disable them in Superme).

1. Unzip into your home directory:
     unzip -o superme-chatgpt-plugin.zip -d ~
   or, to keep your own marketplace.json:
     unzip -o superme-chatgpt-plugin.zip -x .agents/plugins/marketplace.json -d ~
   This provides ~/.agents/plugins/marketplace.json and ~/.codex/plugins/superme/ (with this file).
   Then link this machine's Superme skills folder (once; if ~/.agents/skills/superme is a real folder, move it
   away first):
     {skills_command}
2. Restart the ChatGPT desktop app -> Plugins / Marketplace -> local marketplace "Superme" -> install superme.
3. Node 18+ must be installed (the plugin forwards stdio to the local {mcp_url} through server/bridge.mjs).
4. Keep the Superme backend running; when it is stopped the client sees a connection failure.
5. .mcp.json (env) holds an access token made for this download. Do not share the archive. Superme asks you to
   allow the client when it first connects.
6. Skills come from Superme directly, as superme:<name>. Edits apply at once and a disabled skill can no longer be
   read. The list of names updates when Codex starts again: quit and reopen the ChatGPT desktop app (a new chat
   is not enough) or start the Codex CLI again. Skill changes need no new export.
7. To update the plugin, export again, unzip over the same location, reinstall superme in the ChatGPT desktop app,
   then start a new chat (and a new Codex CLI session).
8. The link names this machine's Superme data directory. On another machine, or after moving the data
   directory, export again from that Superme and repeat these steps.
Superme never writes to any client configuration.
"""
PLUGIN_DIR = ".codex/plugins/superme/"
MARKETPLACE_FILE = ".agents/plugins/marketplace.json"
SKILLS_LINK = ".agents/skills/superme"

SKILLS_README = """Superme - enabled skills

For clients that cannot read Superme's skills folder on this machine (for example claude.ai): upload each
directory the way that client asks. The directory name must stay unchanged (it equals the name in the SKILL.md header).
Claude Code, Codex and the ChatGPT desktop app do not need this archive: they read Superme's skills folder directly
(see Clients in Superme). Delete Superme skills you copied into a client's own skills folder earlier; they would be
listed next to superme:<name>.
Superme never writes to any client configuration or skills directory for you.
"""
CLAUDE_MARKETPLACE = "superme-local"


def mcp_url(host: str, port: int) -> str:
    return f"http://{'[' + host + ']' if ':' in host else host}:{port}/mcp"


TOKEN = "<token>"  # stands for the token where a text is only shown; an export has its own (client_tokens.py)
EXPORT_SNIPPETS = {"claude-code": "claude_code_command", "claude-code-project": "claude_code_mcp_json", "codex": "codex_toml",
                   "generic": "generic_http"}


def skills_command(folder: Path) -> str:
    return f"mkdir -p ~/.agents/skills && ln -sfn {shlex.quote(str(skills_path(folder)))} ~/{SKILLS_LINK}"


def snippets(url: str, token: str, folder: Path) -> dict:
    bearer = f"Bearer {token}"
    return {
        "codex_toml": f'[mcp_servers.superme]\nurl = "{url}"\nhttp_headers = {{ Authorization = "{bearer}" }}',
        "codex_command": f"codex mcp add superme --url {url}  # then add the http_headers line from the snippet to ~/.codex/config.toml",
        "claude_code_command": f'claude mcp add --transport http --scope user superme {url} --header "Authorization: {bearer}"',
        "claude_code_mcp_json": json.dumps({"mcpServers": {"superme": {
            "type": "http", "url": url, "headers": {"Authorization": bearer}}}}, indent=2),
        # The same three facts for any client that connects to an HTTP MCP server with a custom header.
        "generic_http": f"URL: {url}\nTransport: Streamable HTTP\nHeader: Authorization: {bearer}",
        # one-time setup; afterwards each client reads the skills folder that Superme keeps current.
        "claude_code_skills_commands": f"claude plugin marketplace add {shlex.quote(str(folder))}\n"
                                       f"claude plugin install superme@{CLAUDE_MARKETPLACE}",
        "codex_skills_command": skills_command(folder),
    }


def info(url: str, skills: list[tuple[str, Path]], folder: Path) -> dict:
    return {"mcp_url": url, "version": __version__, "node_required": True, "skills_folder": str(folder),
            "skills": [name for name, _ in skills], "snippets": snippets(url, TOKEN, folder)}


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
    """The Codex plugin format (`.codex-plugin/plugin.json`, no agent-plugins.org `$schema`). Codex reads a root plugin.json
    with that schema as an Agent Plugins v1 plugin and hides its MCP tools past 64,000 bytes of specs.
    Skills and MCP servers use Codex's default locations (skills/ when present, .mcp.json), so they are not declared."""
    return {"name": "superme", "version": __version__, "description": DESCRIPTION, "author": {"name": "Superme"},
            "interface": {
                "displayName": "Superme", "shortDescription": "Shared memory, library and tools from your local Superme",
                "developerName": "Superme", "category": "Productivity",
                "composerIcon": "./assets/icon.png", "logo": "./assets/icon.png"}}


def _mcp_json(url: str, token: str) -> dict:
    """config.toml keys; the bridge path is relative to cwd "." (the installed plugin root), the token only in env."""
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


def chatgpt_bundle(url: str, folder: Path, token: str) -> bytes:
    """No skill copies and no link (the unzip of recent macOS versions refuses one with an absolute target): the README gives the
    command that links ~/.agents/skills/superme to this machine's skills folder."""
    def build(archive):
        archive.writestr(MARKETPLACE_FILE, _dump(_marketplace()))
        # The root plugin.json (no schema) overwrites an earlier export's Agent Plugins manifest when unzipped over it.
        plugin = _dump(_plugin())
        archive.writestr(PLUGIN_DIR + "plugin.json", plugin)
        archive.writestr(PLUGIN_DIR + ".codex-plugin/plugin.json", plugin)
        archive.writestr(PLUGIN_DIR + "assets/icon.png", ICON.read_bytes())
        archive.writestr(PLUGIN_DIR + ".mcp.json", _dump(_mcp_json(url, token)))
        archive.writestr(PLUGIN_DIR + "server/bridge.mjs", BRIDGE_MJS)
        archive.writestr(PLUGIN_DIR + "README.txt", CHATGPT_README.format(mcp_url=url, skills_command=skills_command(folder)))
    return _zip(build)


def skills_bundle(skills: list[tuple[str, Path]]) -> bytes:
    def build(archive):
        for name, directory in skills:
            _add_tree(archive, f"{name}/", directory)
        archive.writestr("README.txt", SKILLS_README)
    return _zip(build)


# <data_dir>/clients is a Claude Code local marketplace whose plugin holds the enabled skills. Claude Code loads it in
# place; Codex reaches plugin/skills through ~/.agents/skills/superme and names the skills after plugin.json (superme:<name>).
def skills_path(folder: Path) -> Path:
    return folder / "plugin" / "skills"


def _claude_marketplace() -> dict:
    return {"name": CLAUDE_MARKETPLACE, "owner": {"name": "Superme"},
            "plugins": [{"name": "superme", "source": "./plugin", "description": DESCRIPTION}]}


def _claude_plugin() -> dict:
    return {"name": "superme", "description": DESCRIPTION, "version": __version__}


def _remove(path: Path) -> None:
    if path.is_symlink() or not path.is_dir():
        path.unlink(missing_ok=True)  # a link is removed, never followed
    else:
        shutil.rmtree(path)


def _real_directory(path: Path) -> Path:
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        _remove(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _prune(directory: Path, keep: set[str]) -> None:
    for entry in directory.iterdir():
        if entry.name not in keep:
            _remove(entry)


def _put(directory: Path, name: str, text: str) -> None:
    path, data = _real_directory(directory) / name, text.encode("utf-8")
    if path.is_symlink() or path.is_dir():
        _remove(path)
    if not (path.is_file() and path.read_bytes() == data):  # bytes, so a damaged file is replaced, not a decode error
        temporary = directory / f".{name}.{uuid4().hex}"
        temporary.write_bytes(data)
        os.replace(temporary, path)
    _prune(directory, {name})


def _files(root: Path) -> list[str]:
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


def _same_tree(source: Path, copy: Path) -> bool:
    if copy.is_symlink() or not copy.is_dir():
        return False
    names = _files(source)
    return names == _files(copy) and all(filecmp.cmp(source / name, copy / name, shallow=True) for name in names)


def write_clients(folder: Path, skills: list[tuple[str, Path]]) -> None:
    """Make `folder` hold exactly `skills` (name, copy directory). Skills are added, removed or replaced one by one,
    unchanged ones are left alone, and plugin/ and plugin/skills/ never disappear; anything else in `folder` goes."""
    _real_directory(folder)
    _prune(folder, {".claude-plugin", "plugin"})  # also clears leftovers of an interrupted update
    _put(folder / ".claude-plugin", "marketplace.json", _dump(_claude_marketplace()))
    plugin = _real_directory(folder / "plugin")
    _prune(plugin, {".claude-plugin", "skills"})
    _put(plugin / ".claude-plugin", "plugin.json", _dump(_claude_plugin()))
    target = _real_directory(skills_path(folder))
    _prune(target, {name for name, _ in skills})
    failure = None
    for name, source in skills:
        current = target / name
        try:
            if _same_tree(source, current):
                continue
            staging, previous = folder / f".new-{uuid4().hex}", folder / f".old-{uuid4().hex}"
            shutil.copytree(source, staging)  # complete before it becomes visible
            if current.is_symlink() or current.exists():
                os.rename(current, previous)
            os.rename(staging, current)
            if previous.is_symlink() or previous.exists():
                _remove(previous)
        except OSError as exc:  # one unreadable copy must not hold back the skills after it
            failure = failure or exc
    if failure is not None:
        raise failure

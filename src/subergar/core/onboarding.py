"""Export-only client onboarding: bundles and snippets built in memory; nothing is written to user directories."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import zipfile

from subergar import __version__

DESCRIPTION = "Subergar local capability hub: MCP tools, API endpoints, skills and memory from one local gateway."
PLUGIN_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
MCP_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json"

BRIDGE_MJS = r'''#!/usr/bin/env node
// Subergar stdio bridge: forwards newline-delimited JSON-RPC from stdin to the local
// Streamable HTTP endpoint given as the first argument; the local access token comes from the
// SUBERGAR_TOKEN environment variable (never an argument: other accounts can list arguments).
import { createInterface } from "node:readline";

const url = process.argv[2];
const token = process.env.SUBERGAR_TOKEN || "";
if (!url) {
  process.stderr.write("usage: SUBERGAR_TOKEN=<token> bridge.mjs <mcp_url>\n");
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
async function forward(message) {
  const headers = { "content-type": "application/json", accept: "application/json, text/event-stream", ...auth };
  if (protocolVersion) headers["mcp-protocol-version"] = protocolVersion;
  if (sessionId) headers["mcp-session-id"] = sessionId;
  let response;
  try {
    response = await fetch(url, { method: "POST", headers, body: JSON.stringify(message) });
  } catch {
    if (isRequest(message)) fail(message, "Subergar is not reachable.");
    return;
  }
  const issued = response.headers.get("mcp-session-id");
  if (issued) sessionId = issued;
  if (response.status === 202 || response.status === 204) return;
  if (!response.ok) {
    if (isRequest(message)) fail(message, "Subergar returned HTTP " + response.status + ".");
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
    if (isRequest(message)) fail(message, "Subergar sent an unreadable response.");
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

CHATGPT_README = """Subergar · ChatGPT 桌面端本地插件

1. 把本压缩包解压到你的用户主目录 ~ ，得到 ~/.agents/plugins/marketplace.json 与 ~/.codex/plugins/subergar/ 。
   若 ~/.agents/plugins/marketplace.json 已存在，把本包里 plugins 的条目合并进去（source.path 相对主目录）。
2. 重启 ChatGPT 桌面端 → 插件 / 市场 → 本地市场 "Subergar" → 安装 subergar。
3. 需要本机已安装 Node 18+（插件通过 server/bridge.mjs 把 stdio 转到本机 {mcp_url}）。
4. 保持 Subergar 后台运行；关闭后台时客户端会看到连接失败。
5. 本机访问令牌已写在 mcp.json 的 env 里；在 Subergar 里轮换令牌（删除数据目录 config/token 后重启）后需重新导出。
Subergar 不会写入你的任何客户端配置；重新导出并覆盖同一位置即可更新。
"""
PLUGIN_DIR = ".codex/plugins/subergar/"
MARKETPLACE_FILE = ".agents/plugins/marketplace.json"

SKILLS_README = """Subergar · 已启用的技能

把本压缩包里的每个目录整体复制到：
  Claude Code：~/.claude/skills/<目录名>/
  Codex：      ~/.codex/skills/<目录名>/
目录名必须保持不变（等于 SKILL.md 头部的 name）。Subergar 不会替你写入这些位置。
"""


def mcp_url(host: str, port: int) -> str:
    return f"http://{'[' + host + ']' if ':' in host else host}:{port}/mcp"


def snippets(url: str, token: str) -> dict:
    bearer = f"Bearer {token}"
    return {
        "codex_toml": f'[mcp_servers.subergar]\nurl = "{url}"\nhttp_headers = {{ Authorization = "{bearer}" }}',
        "codex_command": f"codex mcp add subergar --url {url}  # 再把片段里的 http_headers 行加进 ~/.codex/config.toml",
        "claude_code_command": f'claude mcp add --transport http --scope user subergar {url} --header "Authorization: {bearer}"',
        "claude_code_mcp_json": json.dumps({"mcpServers": {"subergar": {
            "type": "http", "url": url, "headers": {"Authorization": bearer}}}}, indent=2),
    }


def info(url: str, skills: list[tuple[str, Path]], token: str) -> dict:
    return {"mcp_url": url, "version": __version__, "node_required": True,
            "skills": [name for name, _ in skills], "snippets": snippets(url, token)}


def _manifest(url: str, token: str) -> dict:
    return {
        "manifest_version": "0.3", "name": "subergar", "version": __version__, "description": DESCRIPTION,
        "author": {"name": "Subergar"},
        "server": {"type": "node", "entry_point": "server/bridge.mjs",
                   "mcp_config": {"command": "node", "args": ["${__dirname}/server/bridge.mjs", url],
                                  "env": {"SUBERGAR_TOKEN": token}}},
        "compatibility": {"platforms": ["darwin"], "runtimes": {"node": ">=18"}},
    }


def _plugin() -> dict:
    return {"$schema": PLUGIN_SCHEMA, "name": "subergar", "version": __version__, "description": DESCRIPTION,
            "author": {"name": "Subergar"}}


def _mcp_json(url: str, token: str) -> dict:
    return {"$schema": MCP_SCHEMA, "mcpServers": {"subergar": {
        "type": "stdio", "command": "node", "args": ["${PLUGIN_ROOT}/server/bridge.mjs", url],
        "env": {"SUBERGAR_TOKEN": token}}}}


def _marketplace() -> dict:
    return {"name": "subergar-local", "interface": {"displayName": "Subergar"},
            "plugins": [{"name": "subergar", "source": {"source": "local", "path": "./" + PLUGIN_DIR.rstrip("/")},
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
        archive.writestr("server/bridge.mjs", BRIDGE_MJS)
    return _zip(build)


def chatgpt_bundle(url: str, skills: list[tuple[str, Path]], token: str) -> bytes:
    def build(archive):
        archive.writestr(MARKETPLACE_FILE, _dump(_marketplace()))
        archive.writestr(PLUGIN_DIR + "plugin.json", _dump(_plugin()))
        archive.writestr(PLUGIN_DIR + "mcp.json", _dump(_mcp_json(url, token)))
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

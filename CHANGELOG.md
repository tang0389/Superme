# Changelog

What changes for you in each release. Superme is in beta: back up before you upgrade.

## 0.35.1 (beta), 2026-12-23

- **Clients:** deleting a client revokes its token, so using it again needs a new setup. If several clients share one
  setup, the token is revoked when the last one is deleted; until then a deleted one only has to be allowed again.
  Clients deleted in 0.35.0 lose their token the first time 0.35.1 starts.
- **Logs:** the window's status checks no longer fill the log, so it reaches back further.

## 0.35.0 (beta), 2026-12-23

- **Clients:** each installation has a token of its own, which opens the shared tools but not Superme's settings.
  Another client cannot use an allowed client's name.
- **MCP servers:** connections stay open between calls, so servers that remember state work. Each agent session has its
  own; clients on the newest MCP protocol, which has no sessions, have one per installation. Commands from Homebrew and
  `~/.local/bin` are found, and a Python given by path is used as written. `npx` and `uvx` work.
- **Editing:** changes an agent makes while you edit a memory or topic are no longer overwritten.
- **Restore:** a failed restore says so. MCP servers and tools you had switched off stay off.
- **Memory:** a recall limited to a scope or tags no longer misses entries, and failed indexing is tried again.
- **Library:** cut lines and pages are marked. Saved web pages no longer load anything from the internet. Agents cannot
  delete citations hidden from them.
- **Saved keys:** Superme asks before it sends one to a new address, and removes it from API answers that repeat it.
- **ChatGPT plugin:** the archive unzips on recent macOS versions; the skills folder is linked with one command.
- **Window:** it connects again when the backend starts late or restarts.

## 0.34.3 (beta), 2026-12-22

The first public beta.

- **One endpoint for every client:** Claude Code, Codex, and other agents share the same MCPs, skills, APIs, and
  customized tools.
- **Library:** agents read and search the documents in your registered folders, and maintain a wiki index and a
  knowledge graph for efficient evidence retrieval and clear relationships.
- **Memory:** agents save and recall research and development experience, with full history.
- **Client control:** you approve each client before it can use anything, and can switch it off at any time.
- **Backups by module:** daily, and whenever you like. Your credentials stay in your macOS Keychain; Superme only
  passes them to the services that need them.

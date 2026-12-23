# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Superme is a local hub for AI clients on macOS (Apple silicon): one loopback server that exposes the user's MCP
servers, API endpoints, Python tools, skills, a document library and a shared memory to every agent through a single
MCP endpoint. Three parts: a Python backend (`src/superme`), a React web UI (`frontend`), and a Tauri window
(`desktop/macos`).

## Commands

Always go through the runners in `scripts/`. They pin every environment, cache, temp and data path inside the checkout
(`.local/`, `.cache/`), strip `*_API_KEY` variables, and set the variables the backend needs. Bare `pytest` or
`python -m superme` will not work: `superme` is not installed as a package (the runner sets `PYTHONPATH=src`), pytest
plugin autoload is off (the runner loads `pytest_asyncio`), and the backend refuses to start without
`SUPERME_WORKSPACE_ROOT`. Bare `npm` and `cargo` run, but put caches and build output where `desktop.py run`,
`package.py` and `clean.py` do not look.

Setup (needs `uv`, Node.js with npm, Rust, `python3`):

```sh
python3 scripts/backend.py sync        # Python 3.12 venv in .local/venv from uv.lock
python3 scripts/frontend.py install    # npm ci in frontend/ (also provides the Tauri CLI)
```

Run:

```sh
python3 scripts/frontend.py build                              # web UI into frontend/dist (the backend serves it)
python3 scripts/backend.py --scope dev run python -m superme   # http://127.0.0.1:8766
python3 scripts/frontend.py dev                                # hot reload on :5173, proxies /backend to :8766
python3 scripts/desktop.py build && python3 scripts/desktop.py run   # the macOS window
python3 scripts/package.py                                     # standalone Superme.app in .local/package/ (then: package.py dmg)
```

Open the UI at `http://127.0.0.1:8766/#token=<token>`, with the token from
`.local/backend/state/<scope>/config/admin-token`.

Checks (the full set expected before a pull request). There is no linter; `typecheck` and `desktop.py check` are the
only static checks.

```sh
python3 scripts/backend.py --scope test test -m "not loopback"
python3 scripts/frontend.py test
python3 scripts/frontend.py typecheck
python3 scripts/desktop.py test
```

Single tests (arguments after the action pass through to pytest, vitest and cargo):

```sh
python3 scripts/backend.py --scope test test tests/memory_search/test_ranking.py::test_name
python3 scripts/backend.py --scope test test tests/graph_core -k migration
python3 scripts/frontend.py test tests/memory.contract.test.tsx        # path relative to frontend/
python3 scripts/frontend.py test tests/memory.contract.test.tsx -t "part of the test name"
python3 scripts/desktop.py test --test packaged                         # one file of desktop/macos/src-tauri/tests
```

Things that change how tests behave:

- `--scope` names the data directory of `run` (`.local/backend/state/<scope>`, one instance lock each, so two
  backends need two scopes) and the pytest `--basetemp` (`.local/backend/pytest/<scope>`). pytest empties its basetemp
  when a run starts, so two test runs at the same time need different scopes.
- Tests marked `loopback` open real local ports and skip unless `SUPERME_LOOPBACK=1`; run them with `-m loopback`
  outside a sandbox. The Rust equivalents are `#[ignore]`: `python3 scripts/desktop.py test -- --ignored`.
- `tests/packaged_app` skips unless `scripts/package.py` has built the app.
- The runner's keyring stores nothing, so saving a credential in a development backend fails. Set
  `SUPERME_KEYRING_BACKEND=superme.core.credentials.MemoryKeyring` (in memory) or `keyring.backends.macOS.Keyring`.
- `run` and `test` are offline (`UV_OFFLINE`); only `sync` and `lock` may download.

Worktrees: each script takes its root from its own location, so a worktree's copy of the scripts needs its own
`sync` and `install`. To share the main checkout's environment instead, the worktree must be registered and live
inside this checkout (`.worktrees/` is ignored): run the main checkout's `backend.py --cwd <worktree> ...`, and
`frontend.py --cwd <worktree>/frontend link` (symlinks `node_modules`) before other frontend actions. `sync`, `lock`
and `install` are refused with `--cwd`. Not verified: many `conftest.py` files assert that the basetemp is inside the
tree that holds the tests, which the shared runner's basetemp is not.

Other scripts: `scripts/clean.py` lists removable caches (`--yes` deletes), `scripts/memory-explain.sh "question"`
shows how memory recall ranks entries on the backend the window started, `scripts/soak.py` is a long-running check
against a running backend.

## Architecture

### Three processes and how they find each other

- **Backend** (`python -m superme`, `src/superme/__main__.py`): one uvicorn worker on `127.0.0.1:8766`. On start it
  writes `<data dir>/server.json` (url, pid, instance id) and creates `<data dir>/config/admin-token` once.
- **Web UI** (`frontend/`): built to `frontend/dist` and served by the backend itself at `/` (`interfaces/http/ui.py`).
  It calls `/backend/api/v1/...`; the `BackendPrefix` middleware strips `/backend`, and the Vite dev server proxies
  the same prefix, so the UI code is identical in both. The token arrives once in the URL fragment (`/#token=`), is
  kept in `localStorage` and sent as a Bearer header (`frontend/src/api/token.ts`).
- **Window** (`desktop/macos/src-tauri`): a WebView over the backend, with no bundled UI of its own beyond a
  "connecting" page. It reads `server.json`, probes `/health`, starts the backend if none is running, and loads the
  backend URL with the token. `backend.rs` has two layouts: `Repo` (development: starts the backend through
  `scripts/backend.py`, paths baked in by `build.rs`) and `Packaged` (`SUPERME_PACKAGED=1`: the bundled Python and UI
  inside the app, data in `~/Library/Application Support/Superme`, macOS Keychain). The page talks to the window
  through `superme-window://` URLs (folder picker, reveal in Finder).

### Backend layering

`src/superme/app.py:create_app` is the single composition root: it builds one `HubRuntime` and every manager
(`MCPManager`, `APIGateway`, `ToolManager`, `SkillManager`, `MemoryStore`, `MemoryRetrieval`, `Library` with its
`Graph` and `Wiki`, `ClientRegistry`, `CredentialStore`), puts them on `app.state`, and mounts two interfaces over
them:

- `interfaces/http/routes.py`: the management REST API under `/api/v1`, which the web UI is built on. Each handler takes a
  manager from `app.state` through a `ready_*` helper and runs it with `run_in_threadpool`.
- `interfaces/mcp.py`: the `/mcp` endpoint (FastMCP, streamable HTTP, stateful sessions) that agents connect to.
  `GatewayProvider` builds the tool list on every request from what is enabled in SQLite: upstream MCP tools, API
  endpoints, Python tools, plus the fixed memory, library and skill tools. `ClientMiddleware` enforces per-client
  approval and appends the tool map (`interfaces/tool_map.py`) to the handshake instructions.

`core/` is synchronous and knows nothing about HTTP; the interfaces call it off the event loop. `HubRuntime`
(`core/runtime.py`) owns the lifecycle for one data directory: path validation, instance lock, settings, token,
SQLite store and migrations, logger.

### Data model

- One SQLite file (`state/superme.sqlite`) through SQLAlchemy Core tables in `core/store.py`. Reads use
  `store.transaction()`, writes `store.transaction(write=True)` (`BEGIN IMMEDIATE`).
- A row in `resources` (type `mcp`, `skill`, `api`, `tool`) carries name, enabled and `version`; a per-type table
  keyed by `resource_id` carries the rest. Each manager returns a merged DTO. Updates and deletes take
  `expected_version` and fail with `version_conflict` (409) when it is stale.
- Every tool exposed at `/mcp` has a `gateway_name` that is unique across MCP tools, API endpoints and Python tools,
  and never one of `RESERVED_GATEWAY_NAMES` (`store.gateway_names`).
- Schema changes: add `_migration_N`, append it to `MIGRATIONS`, bump `SCHEMA_VERSION`, and add any new table to the
  check at the end of `SQLiteStore.migrate`. A table that holds user data also belongs in `backup.DATA`. Migration
  tests load an older schema from `tests/*/fixtures/vN.sql`.
- Secrets live only in the keyring (`core/credentials.py`); SQLite holds references. Backups never include them.
- Memory: entries with an FTS5 index in SQLite are the source of truth; the semantic layer (local Qdrant under
  `<data dir>/memory/qdrant`) is optional and rebuildable, and its embedding and rerank models are API endpoints
  called through the gateway.
- Library folders are read-only for Superme. The graph and the wiki are stored in SQLite and may only cite files in
  registered folders.

- MCP upstream sessions: `core/mcp_sessions.py` keeps one open client per agent session and server (per installed
  client where the protocol has no sessions, 2026-07-28 on), dropped when the
  server or its secrets change, when either side ends, after ten idle minutes, or on an error of the connection. A call that
  was sent is never sent again.

### Conventions the code relies on

- **Fixed error messages.** `HubError(code, message, status)` never contains submitted values. HTTP errors are
  `{"error": {"code", "message", "request_id"}}`; the UI maps `code` to its own text. FastAPI validation details and
  uvicorn logs are suppressed for the same reason.
- **Allowlisted logging.** `core/logging.py` writes JSONL with a fixed vocabulary: an event not in `_EVENTS` is
  recorded as `application_event`, a route not in `_ROUTES` as `unknown`, and a field it does not know is dropped
  without an error. A new event or field therefore needs an entry there to show up in the log.
- **Managed paths.** The runtime's own files (settings, token, database, log, lock, `server.json`) go through
  `RuntimePaths` (`core/paths.py`), which rejects symlinks and anything outside `SUPERME_WORKSPACE_ROOT`. Development
  sets that to the checkout; the packaged app to the home folder.
- **Loopback boundary.** `ManagementBoundaryMiddleware` (`interfaces/http/boundary.py`) checks the Host and Origin
  headers, handles CORS for the Vite origin, and requires a Bearer token: `config/admin-token` on `/api/*` (web
  UI and window), a client token on `/mcp`. `/health` and
  `/ready` need no token.
- **Client identity.** Every client export mints its own token (`core/client_tokens.py`, hashes only in SQLite), and a
  client is that token plus the name it reports (`clients.Identity`): a name alone gets nobody in, and a session belongs
  to the token that opened it (`ClientSessions`). `/api/*` accepts no client token.
- **Client approval.** A client is registered when it first lists or calls tools, not at the handshake. States are
  `pending`, `enabled`, `disabled`; a pending client can list tools but not call them, and the window brings the
  approval dialog to the front.
- **Files and addresses from others are bounded.** YAML goes through `core/safe_yaml.py` (no aliases), backup ZIPs through
  `backup._member`, icon downloads through `icons._fetch` (public https hosts only). A saved secret goes to a new host only
  with `keep_secrets` in the PATCH.
- **Superme never edits a client's settings.** `core/onboarding.py` only builds downloads and snippets.

### Tests

- Backend tests are grouped by feature under `tests/<feature>/`, each with its own `conftest.py` (there is no root
  conftest). Most build the app in process with `create_app(..., require_token=False, enable_new_clients=True)`,
  where needed with a `MemoryKeyring` and a mock HTTP transport in place of the Keychain and the network. Every path
  a test writes stays inside the checkout.
- Frontend tests (`frontend/tests/*.contract.test.tsx`) render the real `App` in jsdom against a mocked `fetch` built
  from the `*-fixture.ts` files.
- Desktop tests cover the plain functions in `backend.rs`; they need no Tauri window.

## Project rules

- Text in the app, tool descriptions and documents is English and short. Tests enforce it: no CJK characters in
  `frontend/src`, the window pages, `lib.rs`, `core/onboarding.py` or `interfaces/mcp.py` (`tests/english_ui`,
  `frontend/tests/english.contract.test.tsx`).
- The version string is repeated in `src/superme/__init__.py`, `pyproject.toml`, `frontend/package.json`,
  `desktop/macos/src-tauri/Cargo.toml`, `CITATION.cff`, `README.md` (badge and BibTeX) and `CHANGELOG.md`.
  `scripts/package.py` and the client exports read it from `__init__.py`.
- Dependencies are pinned exactly in `pyproject.toml` and `frontend/package.json`. `backend.py lock` and
  `frontend.py lock` rewrite the lock files (the npm one works offline, from the cache); `sync` and `install` then
  install from them.

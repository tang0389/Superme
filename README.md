<div align="center">

<img src="docs/assets/icon.png" width="96" alt="Superme icon">

# Superme

**Set it up once. Every agent has it.**

[![Release](https://img.shields.io/badge/release-v0.35.0%20beta-8b5cf6)](https://github.com/tang0389/Superme/releases)
[![macOS 12+](https://img.shields.io/badge/macOS-12%2B%20Apple%20silicon-18181b?logo=apple)](#install)
[![License](https://img.shields.io/badge/license-Apache--2.0-3b82f6)](LICENSE)

[Download](https://github.com/tang0389/Superme/releases) ·
[Website](https://tang0389.github.io/Superme/) ·
[Install](#install) ·
[Build from source](#build-from-source)

</div>

**Using several AI agents, and tired of setting up each one from scratch?** You're not alone. Superme is a free,
open-source solution: one local hub that all your agents share.

> **News**<br>
> 2026-12-07 - Several companies published [a joint letter](https://interoperable-context.org/en/letter) calling for
> context that works across agents.

<p align="center">
  <img src="docs/assets/hub.svg" width="720" alt="Agents on the left share MCPs, skills, APIs, custom tools, library and memory through Superme on your Mac">
</p>

> [!NOTE]
> Superme is in beta. Back up before you upgrade.

## What you get

- **One endpoint:** add an MCP server, skill, API or Python tool once, and every agent can use it.
- **Library:** agents search the documents in your folders, and keep a wiki and a knowledge graph that cite them.
- **Memory:** what one agent learns, the next one can recall. You can edit, pin or switch off any entry.
- **Control:** a new client works only after you allow it.
- **Backups:** daily, or whenever you like.

## See it work

One agent finds out why an expense report was sent back. Another gets the next one right.

<p align="center">
  <a href="https://tang0389.github.io/Superme/#demo"><img src="docs/assets/demo-cover.jpg" width="720" alt="Watch the one-minute demo"></a>
</p>

## Install

You need a Mac with Apple silicon and macOS 12 or later.

1. Download the `.dmg` from [Releases](https://github.com/tang0389/Superme/releases).
2. Open it and drag **Superme** to **Applications**.
3. Open Superme. The first time, allow it under **System Settings → Privacy & Security → Open Anyway**.
4. Open **Clients** and connect your agents. Superme shows the steps for each one.

To check the download, compare `shasum -a 256 <file>.dmg` with the value on the release page.

**To upgrade,** quit Superme with ⌘Q, then replace the app. Your data stays in
`~/Library/Application Support/Superme`.

## Private by design

- **Local:** the server listens on `127.0.0.1` only, and every request needs an access token.
- **Each client has its own token,** made when you install it. It opens the shared tools, not Superme's settings.
- **Your credentials** stay in your macOS Keychain. Superme only passes them to the services that need them.
- **Your data** stays on your Mac. Only what your agents read, and the calls to the services you add, leave it.
- **Your client settings** are never edited. You install the downloads and commands Superme gives you.

## Good to know

- **Approval is not a sandbox.** It stops a client from using Superme before you allow it, or in another client's
  name. An agent that can run shell commands as you can also read your files, including Superme's own access tokens.
- **MCP servers must be installed first.** Superme does not start `npx` or `uvx`, which can download new code at every
  start. Install the server (`npm install -g` or `uv tool install`), then enter its command. A script or `sh -c` that
  calls them is not detected.
- **Icons come from the internet.** To show a logo, Superme asks GitHub or the website of the service you added. Nothing
  else about you is sent.
- **Hiding a memory does not rewrite its topic.** A topic's summary may still repeat what the entry said, and has no
  history. Edit the summary too.
- **Citations follow file contents.** After you edit a cited file, a citation may point to an unchanged copy of the old
  version elsewhere in your library.

## Build from source

You need [uv](https://docs.astral.sh/uv/), Node.js with npm, Rust, and `python3`.

```sh
git clone https://github.com/tang0389/Superme.git
cd Superme
python3 scripts/backend.py sync        # Python 3.12 and the backend dependencies
python3 scripts/frontend.py install    # Web UI and Tauri dependencies
python3 scripts/package.py             # Superme.app in .local/package/
python3 scripts/package.py dmg         # optional: a disk image
```

Everything stays inside the checkout. To run and test a development version, see [CONTRIBUTING.md](CONTRIBUTING.md).

## Citation

If Superme helps your research, please cite it. **Cite this repository** on GitHub gives other formats.

```bibtex
@software{superme,
  author  = {Tang, Ziyuan and Xu, Tianshi},
  title   = {Superme: a local hub for AI clients on macOS},
  year    = {2026},
  version = {0.35.0},
  url     = {https://github.com/tang0389/Superme}
}
```

## License

[Apache License 2.0](LICENSE). Keep the [NOTICE](NOTICE) file when you redistribute Superme. The app lists the
software it includes in `Contents/Resources/THIRD_PARTY_NOTICES.txt`.

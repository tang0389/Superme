# Contributing

Bug reports, ideas and pull requests are welcome.

## Report a bug

Open an issue with:

- the Superme version (select the app in Finder, then File → Get Info) and your macOS version
- what you did, what you expected and what happened
- the relevant lines of `~/Library/Application Support/Superme/logs/`, if any

Remove tokens, file paths and other private details first. To report a security problem, use **Security → Report
a vulnerability** on GitHub instead of a public issue.

## Send a change

1. For anything larger than a small fix, open an issue first so we can agree on the approach.
2. Set up the project as described under [Develop](#develop).
3. Keep the change focused and add a test for the behavior it changes.
4. Run the checks:

   ```sh
   python3 scripts/backend.py --scope test test -m "not loopback"
   python3 scripts/frontend.py test
   python3 scripts/frontend.py typecheck
   python3 scripts/desktop.py test
   ```

5. Open a pull request that says what changes for the user.

Text in the app, tool descriptions and documents is English and short.

## Develop

All environments, caches, test data and build output stay inside the checkout, under `.local/` and `.cache/`.

```sh
python3 scripts/backend.py sync
python3 scripts/frontend.py install
python3 scripts/frontend.py build                                  # Web UI into frontend/dist
python3 scripts/backend.py --scope dev run python -m superme        # http://127.0.0.1:8766
```

- **Opening the UI:** a development backend keeps its data in `.local/backend/state/<scope>`. Open
  `http://127.0.0.1:8766/#token=<token>`, taking the token from that folder's `config/admin-token`.
- **Credentials:** the runner uses a keyring that stores nothing, so saving a credential fails. Set
  `SUPERME_KEYRING_BACKEND=superme.core.credentials.MemoryKeyring` for an in-memory store, or
  `keyring.backends.macOS.Keyring` to use the Keychain.
- **Hot reload:** `python3 scripts/frontend.py dev` serves the UI at `http://127.0.0.1:5173` and proxies to the
  backend on port 8766.
- **The window:** `python3 scripts/desktop.py build`, then `python3 scripts/desktop.py run`. A development window
  keeps data in `.local/backend/state/desktop` and uses the login Keychain.
- **Restore:** while the backend is stopped,
  `python3 scripts/backend.py --scope dev run python -m superme --restore <backup.zip>` restores the data modules of
  a backup into that scope's data folder, then exits.
- **Clean up:** `python3 scripts/clean.py` lists caches that can be removed. Add `--yes` to delete them.

Tests marked `loopback` open real local ports. Run them with `SUPERME_LOOPBACK=1` and `-m loopback`.

## License

Contributions are licensed under the [Apache License 2.0](LICENSE), like the rest of the project.

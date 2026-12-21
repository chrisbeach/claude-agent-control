# Contributing

Bug reports and pull requests are welcome. For a new feature or another board, open an
issue first.

**Reporting a bug**: give the machine (OS, Python), `claude --version`, what the display
shows, the hub's `/healthz` and its log. Remove host names, session titles and keys.

**Tests** (CI runs them all, and the installer on Linux and macOS):

| Part | Run |
|---|---|
| Hub | `cd hub && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest -q` |
| Desktop helper | `hub/.venv/bin/python -m pytest -q desktop/tests` |
| Settings | `cd firmware/tools && python3 -m unittest test_board_settings` |
| Display UI | `cd firmware/sim && make test check-png` (no board needed) |
| Firmware | `./install.sh firmware --yes --no-flash` |

**Constraints**

- `hub/agent_control/probe.py`, `launch.py` and `claude_hook.py` are piped to other
  machines: one file each, standard library only, Python 3.8+.
- `install.sh` runs on bash 3.2 (a Mac's own).
- Text for the display is capitals A to Z, digits and punctuation, prepared in `fleet.py`.
- Say in the pull request whether a firmware change has been tried on a board.
- Use made-up names in tests, screenshots and examples, never real session data.

Contributions are under the [Apache License 2.0](LICENSE).

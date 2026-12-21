# Hub

A FastAPI service that collects the live Claude Code sessions on your machines and
serves them to the display.

![The display long-polls the hub for sessions and sends taps back; the hub runs a probe on each machine, as a child process on its own and over SSH on the others, and runs a tap's command on the session's machine (agent-control-window on a GNOME desktop)](../docs/how-it-works.svg)

- **`probe.py`**: one stdlib-only file (Python 3.8+) that prints the machine's sessions
  every few seconds, from `claude agents --json` plus each session's transcript.
- **`hub.py`**: runs one probe per machine, locally or piped to `ssh <target> python3 -`
  (nothing installed remotely but the optional hook below). `fleet.py` shapes the result for the display;
  `config.py`, `remote.py`, `usage.py` and `metrics.py` do what they say; `cli.py` runs `claude -p` for the hub.
- **`claude_hook.py`**: adds the Claude Code hook that lets a waiting session's row say
  what it asks (see [The Claude Code hook](#the-claude-code-hook)).

Each probe's SSH connection is reused (ControlMaster) for taps and "+".

## Install and run

Needs Python 3.10+ here, and on every other machine `claude` (2.1.162+) plus `python3` 3.8+.
`claude` is found in the usual install locations (Homebrew, npm, nvm, Volta, Bun,
`~/.local/bin`), or set `CLAUDE_BIN`.

`../install.sh hub` does everything below and installs a service; without `hub`, it also
connects a display it finds on your network. By hand:

    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
    mkdir -p ~/.config/agent-control
    python3 -c "import secrets; print(secrets.token_urlsafe(24))" > ~/.config/agent-control/device_key
    chmod 600 ~/.config/agent-control/device_key
    cp .env.example .env             # set at least AGENT_CONTROL_HOSTS
    ./run.sh                         # listens on :8767

    curl -s localhost:8767/healthz   # check it

To keep it running: `examples/agent-control.service` (systemd user unit) or, on a Mac,
`examples/io.github.chrisbeach.agent-control.plist` (LaunchAgent; runs only while logged
in, logs to `~/Library/Logs/agent-control/hub.log`; keep the checkout out of
`~/Documents`).

A Mac can be a listed machine, but nothing here raises windows or opens sessions on
macOS: set its `AGENT_CONTROL_FOCUS_COMMAND_<LABEL>` empty.

### Removing it

    systemctl --user disable --now agent-control && rm ~/.config/systemd/user/agent-control.service
    launchctl bootout gui/$(id -u)/io.github.chrisbeach.agent-control   # on a Mac, in place of the line above
    rm -f ~/Library/LaunchAgents/io.github.chrisbeach.agent-control.plist
    python3 agent_control/claude_hook.py --remove                       # on each machine that has the hook
    rm -rf ~/.config/agent-control ~/.cache/agent-control ~/.local/share/agent-control

Then `../desktop/install.sh --uninstall` if you installed it, and delete the checkout.

Tests: `.venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest -q`

## Configuration

Set in `.env` (see `.env.example`). Bad values stop the hub with
`agent-control cannot start: <reason>`; unknown `AGENT_CONTROL_*` names are warned about.

| Variable | Default | |
|---|---|---|
| `AGENT_CONTROL_HOSTS` | this machine | Up to 6, comma-separated, in display order. Each is an ssh name or `LABEL=target` (`target` may be `local`). SSH must work without a prompt. |
| `AGENT_CONTROL_DEVICE_KEY_FILE` | `~/.config/agent-control/device_key` | Shared bearer key. Or give it directly in `AGENT_CONTROL_DEVICE_KEY`. |
| `AGENT_CONTROL_PORT`, `_BIND` | `8767`, `0.0.0.0` | |
| `AGENT_CONTROL_NEW_SESSION_HOST` | (no "+") | Machine the "+" opens a session on. |
| `AGENT_CONTROL_NEW_SESSION_LAUNCHER` | | `.desktop` launcher id to start there. |
| `AGENT_CONTROL_FOCUS_COMMAND` | (tap only highlights) | Command that raises a window; see below. |
| `AGENT_CONTROL_FOCUS_COMMAND_<LABEL>` | the above | Per-machine override; empty turns it off. |
| `AGENT_CONTROL_CLAUDE` | `claude` if found | CLI for to-do lines and usage gauges; empty turns the to-do lines off. |
| `AGENT_CONTROL_USAGE_WINDOWS` | `seven_day=WEEK,seven_day_fable=FABLE,five_hour=5H` | Up to 3 usage gauges, `window=LABEL`; empty turns them off. |
| `AGENT_CONTROL_INTERVAL` | `3` | Seconds between probes. |
| `AGENT_CONTROL_PROTECT_STATUS` | `0` | `1` puts `/healthz` and `/metrics` behind the key. |
| `AGENT_CONTROL_TIMEZONE` | this machine's | POSIX TZ sent to the display. |

## Endpoints

| | |
|---|---|
| `GET /api/fleet?rev=…&wait=25` | Sessions, long-polled until `rev` changes. Bearer key. |
| `POST /api/focus?key=…` | Raise a session's window. Bearer key. |
| `POST /api/new` | Open a new session. Bearer key. |
| `GET /healthz` | Per-machine status and last error. |
| `GET /metrics` | Prometheus metrics. |

## Session states

In display order: `waiting` (permission prompt, question, or a turn you interrupted),
`failed`, `done` (used and now at rest), `working`, `running` (headless `claude -p`),
`idle` (never used), `stopped`. A machine silent for 12 s shows as OFF.

## Titles

Your `/rename` title, else Claude's generated one, else the latest prompt or summary,
else the first prompt.

## Tap to raise a window

A tap runs the focus command on the session's machine with `{id}`, `{pid}`, `{state}`
and `{title}` filled in (`{title}` is already shell-quoted; don't quote it again). Exit
0 shows WINDOW RAISED; on failure, a stderr line `agent-control: <reason>` is shown.

On GNOME, install [`desktop/`](../desktop/README.md) on each machine and set:

    AGENT_CONTROL_FOCUS_COMMAND='$HOME/.local/bin/agent-control-window raise {pid} --highlight {state} {title}'

Elsewhere, write your own (`wmctrl`/`xdotool` on X11, `tmux switch-client` under tmux).

## The "+" button

`launch.py` runs the named `.desktop` launcher on `AGENT_CONTROL_NEW_SESSION_HOST` with
`systemd-run --user`, so the terminal gets the desktop's environment. Needs a Linux
desktop with a systemd user manager. On GNOME, `desktop/install.sh` provides
`agent-control-new`; elsewhere start from `examples/claude-terminal.desktop`.

## To-do lines

When a session stops, the hub asks `claude -p --model haiku` (one short call per
finished turn) to summarise what it needs from you, e.g. "APPROVE GIT PUSH ORIGIN
MAIN". A line starting NOTHING dims the row. The calls run under this machine's Claude
login, whichever machine the session is on. One that fails is tried again, less and less often.

A session waiting at a permission prompt or a question needs the hook below for its line.

## The Claude Code hook

Installing a small hook in Claude Code allows the claude-agent-control display to summarise what a 
session is asking, e.g. "APPROVE GIT PUSH ORIGIN MAIN". Without the hook, a session waiting at a 
permission prompt or a question says only PERMISSION PROMPT or INPUT NEEDED. Each machine needs 
its own hook. `../install.sh hub` offers to add it where it is missing, or:

    python3 agent_control/claude_hook.py                      # this machine
    ssh <machine> python3 - < agent_control/claude_hook.py    # another machine

This adds one `PermissionRequest` entry to Claude Code's `~/.claude/settings.json` that
saves the pending call to `~/.cache/agent-control/asked/`, readable by you only. It
decides nothing, and running sessions use it from their next prompt. `--remove` takes it
out; `--check` says whether it is there and `--show` prints the settings block, changing nothing.

## Usage gauges

Every 5 minutes the hub asks Claude Code how much of the plan is used
(`claude -p "/usage"`, which costs no tokens), under this machine's login. The windows are
`five_hour`, `seven_day` (all models) and one per model with a weekly limit of its own, such
as `seven_day_fable`; one your plan does not report is left out. An API key has none.

Figures older than 30 minutes are hidden.

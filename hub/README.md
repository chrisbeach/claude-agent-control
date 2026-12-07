# Hub

A small FastAPI service that knows every live Claude Code session on the machines
you list, and serves them to the display.

![The display long-polls the hub for sessions and sends taps back; the hub runs a probe on each machine, as a child process on its own and over SSH on the others, and runs a tap's command on the session's machine (agent-control-window on a GNOME desktop)](../docs/how-it-works.svg)

- **Probe** (`agent_control/probe.py`, one file, standard library only, Python 3.8 or
  later): prints the machine's sessions as a JSON line every few seconds. The list is
  `claude agents --json`, the CLI's machine-readable session list; everything else
  about a session is read straight from its transcript file: whether it has been
  used, its title, when it last wrote, its token cost and (once it has been used)
  its last turn.
- **Hub** (`agent_control/hub.py`): keeps one probe running per machine: as a child
  process on its own machine, and as `ssh <target> python3 -` on the others (the
  script is piped to that machine's plain `python3`, so nothing has to be installed
  there). `agent_control/fleet.py` turns the reports into what the display prints:
  upper-cased, sorted, counted. Beside it, `config.py` reads and checks the settings,
  `remote.py` runs commands on the other machines, `usage.py` fetches the usage
  gauges' figures and `metrics.py` writes `/metrics`.

A remote probe's `ssh` is also that machine's SSH master, with its control socket in
`~/.cache/agent-control/ssh` on the hub's machine. A tap's focus command and the "+"
launcher go down that connection, so they start without a new SSH handshake; when no
probe to that machine is up, they connect on their own. If the hub user's home
directory has too long a path for a Unix socket there (over 37 characters), the log
says so and every command connects on its own.

## Install and run

The hub's own machine needs Python 3.10 or later. Every machine you list needs the
`claude` CLI, and each of the others a `python3` at 3.8 or later for the probe, the
one a non-interactive `ssh <target> python3` finds (a Mac's own 3.9 will do). Nothing
else is installed there. `claude` is looked for where Claude Code's installers put
it, as an SSH command's `PATH` is bare: `CLAUDE_BIN` if set, then `PATH`,
`~/.local/bin`, `~/.claude/local`, Homebrew's `/opt/homebrew/bin` and
`/usr/local/bin`, npm's `~/.npm-global/bin` and `/usr/bin`, nvm's (newest Node first),
Volta's and Bun's.

An earlier version gave other machines a venv with the Claude Agent SDK
(`bootstrap-host.sh`). It is no longer used; to remove it, run
`rm -rf ~/.local/share/agent-control/venv` on each of them.

A Mac can be listed (tested with one: Apple Silicon, `claude` from the native
installer, the hub on Linux). Its sessions are listed and counted like any other
machine's, with titles, the done/idle distinction and to-do lines. Nothing in this
repository raises a window or opens a session on macOS, though. With
`AGENT_CONTROL_FOCUS_COMMAND` set to `desktop/`'s tool, which is for GNOME, set
`AGENT_CONTROL_FOCUS_COMMAND_<LABEL>` empty for the Mac (or to a tool of your own):
a tap on its rows then says WINDOW SWITCHING IS NOT SET UP FOR \<HOST> rather than
THE FOCUS COMMAND IS NOT INSTALLED ON \<HOST>. The "+" needs a Linux desktop with a
systemd user manager.

`../install.sh hub` does all of this, asks which machines to show, checks that `ssh`
and `python3` work on each of the others, and installs and starts the systemd user
unit (on a Mac, a LaunchAgent: see below). By hand:

    cd hub
    python3 -m venv .venv            # Debian/Ubuntu: sudo apt install python3-venv first
    .venv/bin/pip install -r requirements.txt
    mkdir -p ~/.config/agent-control
    python3 -c "import secrets; print(secrets.token_urlsafe(24))" > ~/.config/agent-control/device_key
    chmod 600 ~/.config/agent-control/device_key
    cp .env.example .env             # then edit: at least AGENT_CONTROL_HOSTS
    ./run.sh                         # listens on :8767

Check it from another terminal:

    curl -s localhost:8767/healthz
    curl -s -H "Authorization: Bearer $(cat ~/.config/agent-control/device_key)" localhost:8767/api/fleet

To keep it running, `examples/agent-control.service` is a systemd user unit.

The hub can also run on a Mac. There `install.sh hub` installs a LaunchAgent,
`~/Library/LaunchAgents/io.github.chrisbeach.agent-control.plist` (made from
`examples/io.github.chrisbeach.agent-control.plist`, whose comments give the steps by
hand). It starts the hub when you log in and again whenever it stops, and logs to
`~/Library/Logs/agent-control/hub.log`. A LaunchAgent runs only while someone is
logged in at the Mac's screen, so for a hub that is always on, turn on automatic
login. macOS's privacy protection may stop it reading a checkout in `~/Documents`,
`~/Desktop` or `~/Downloads`: keep the checkout elsewhere.

Tests: `.venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest -q`.

## Configuration

Environment variables, read from `.env` by `run.sh` (all optional; `.env.example`
explains each one):

| Variable | Default | |
|---|---|---|
| `AGENT_CONTROL_HOSTS` | this machine | Machines to show, comma-separated, in display order (1 to 6, no label twice). An entry is a `name`, which is both the label shown and the ssh destination (this machine when it is its short host name), or `LABEL=target`, where `target` is an ssh destination (an alias, `user@host`, an address) or `local` for this machine. A label has no spaces, quotes, `\`, `=` or `,`; a target does not start with `-`. The others are reached with `ssh <target>` as the hub's user, non-interactively (`BatchMode=yes`), so a key without a passphrase prompt is needed. A Mac can be one of them: see [Install and run](#install-and-run). |
| `AGENT_CONTROL_DEVICE_KEY_FILE` | `~/.config/agent-control/device_key` | The shared secret the display sends as a bearer token. `AGENT_CONTROL_DEVICE_KEY` gives the key itself instead. Without a key the hub does not start. |
| `AGENT_CONTROL_PORT`, `AGENT_CONTROL_BIND` | `8767`, `0.0.0.0` | Where the hub listens. |
| `AGENT_CONTROL_NEW_SESSION_HOST` | empty (no "+") | The machine whose desktop the display's "+" opens a new session on: one of the labels in `AGENT_CONTROL_HOSTS`, or a `name` or `LABEL=target` as there. |
| `AGENT_CONTROL_NEW_SESSION_LAUNCHER` | empty | The `.desktop` launcher the "+" starts there (its id: `agent-control-new` on a GNOME desktop set up with `desktop/install.sh`, or your own, e.g. `claude-terminal`). Needed when `AGENT_CONTROL_NEW_SESSION_HOST` is set. |
| `AGENT_CONTROL_FOCUS_COMMAND` | empty (a tap only highlights) | The command a tap runs to raise a session's window, with `{id}`, `{pid}`, `{state}` and `{title}` filled in; see below. |
| `AGENT_CONTROL_FOCUS_COMMAND_<LABEL>` | `AGENT_CONTROL_FOCUS_COMMAND` | One machine's own focus command. `<LABEL>` is its label in capitals with anything but a letter or digit as `_` (`laptop`: `LAPTOP`, `my-box`: `MY_BOX`). Empty: a tap on that machine's rows says WINDOW SWITCHING IS NOT SET UP FOR \<HOST>. |
| `AGENT_CONTROL_CLAUDE` | the `claude` CLI, if found | The CLI that writes the to-do lines. Empty switches them off. |
| `AGENT_CONTROL_PROMETHEUS` | empty (no gauges) | Prometheus base URL (`http://` or `https://`) for the usage gauges; see below. |
| `AGENT_CONTROL_USAGE_WINDOWS` | `seven_day=WEEK,seven_day_fable=FABLE,five_hour=5H` | Which allowance windows get a gauge, in order, and their labels, each `window=LABEL` (at most 3 windows; a label is cut to 5 characters). Empty: no gauges. |
| `AGENT_CONTROL_INTERVAL` | `3` | Seconds between probe reports (above 0). |
| `AGENT_CONTROL_PROTECT_STATUS` | `0` | `1`: `/healthz` and `/metrics` need the device key as a bearer token too. |
| `AGENT_CONTROL_TIMEZONE` | this machine's | The POSIX TZ string `/api/fleet` gives as `tz` (1 to 63 of `A-Z a-z 0-9 < > + - , . / :`). By default it is read from the zone `$TZ` names, else `/etc/localtime`. The display shows its clock in it while its own `timezone` setting is `auto`, the default. |

The hub checks every setting as it starts. A value it cannot use (a label given twice, a "+"
host without a launcher, a port that is not one, a usage window that is not
`window=LABEL`, no device key) stops it, with `agent-control cannot start: <reason>` in its log and
exit status 2. A setting that is set but empty means its default, except
`AGENT_CONTROL_CLAUDE`, `AGENT_CONTROL_USAGE_WINDOWS` and the
`AGENT_CONTROL_FOCUS_COMMAND_<LABEL>` ones, where empty means off. An
`AGENT_CONTROL_*` variable that is not a setting is logged and ignored:
`AGENT_CONTROL_FOCUS_COMMANDS is not a setting of the hub and is ignored (did you mean
AGENT_CONTROL_FOCUS_COMMAND?)`.

## Endpoints

| | |
|---|---|
| `GET /api/fleet[?rev=…&wait=25]` | The display's view. Bearer = the device key. Given the `rev` it last saw, the answer is held until something changes or `wait` seconds pass. Its `tz` is the hub machine's time zone as a POSIX TZ string (see `AGENT_CONTROL_TIMEZONE`), left out when it cannot be told. |
| `POST /api/focus?key=…` | Raise that session's window (a tap on its row). Bearer = the device key. Answers `{ok, message}`, the message ready to print. |
| `POST /api/new` | Open a new session (the "+"). Bearer = the device key. Answers `{ok, message}`. |
| `GET /healthz` | Per machine, by label: reporting or not, last error. |
| `GET /metrics` | Prometheus text: loop heartbeat and restarts, per-machine probe state (label `probed_host`), sessions by state. |

`/healthz` and `/metrics` are open to anyone who can reach the port, unless
`AGENT_CONTROL_PROTECT_STATUS=1`. Then they need the device key too, and a Prometheus
scrape job gives it:

    - job_name: agent-control
      authorization:
        credentials: <the device key>
      static_configs:
        - targets: ["devbox:8767"]

## Session states

In the order the list shows them: `waiting` (blocked on you: a permission prompt, a
question, or a turn you interrupted), `failed` (a background session), `done` (it has
finished what it was asked: a result to look at), `working`, `running` (a headless
`claude -p` run: alive, no finer state), `idle` (a session nobody has used yet) and
`stopped`.

The CLI has one word, "idle", for every session at rest. The hub calls such a
session `done` when it has been used (it has a transcript with something in it) and
`idle` when it has not. `done` lasts until the next prompt or the end of the session.

A session at rest whose last turn you interrupted (Esc mid-turn, or a tool call turned
down at its permission prompt) is `waiting`, shown as NEEDS INPUT, not `done`: it
stopped short and wants to be told what to do next. The probe sees this in the
transcript, where the newest message is the CLI's "[Request interrupted by user]"
marker, and adds `"interrupted": true` to the session. Its time counts from the
moment it was stopped, and a new prompt makes it `working` again.

A machine whose probe has been silent for 12 s is shown as OFF and its sessions are
withdrawn.

## Titles

A session's title is the first there is of: the one you gave it (`/rename`), the one
Claude Code generated, the last prompt or summary near the end of its transcript,
and its first prompt. The probe reads only the first and last 64 KB of the
transcript, so a long session costs no more than a short one. The display shows
titles in plain ASCII capitals (its font is Latin only): accents are dropped, and a
title with no Latin letters at all shows as the session's name, or UNTITLED.

## Tap to raise a window

A tap on a row runs `AGENT_CONTROL_FOCUS_COMMAND` (or that machine's own
`AGENT_CONTROL_FOCUS_COMMAND_<LABEL>`) on the session's own machine (in a shell there,
or over SSH), with these filled in:

- `{id}`: the session id (a UUID).
- `{pid}`: the `claude` process id.
- `{state}`: the row's state, one of `working`, `waiting` (shown as NEEDS INPUT),
  `done`, `failed`, `running`, `idle` or `stopped`.
- `{title}`: the row's title as the display shows it (capitals, plain ASCII), already
  shell-quoted into one word by the hub. Use it bare, not inside quotes of your own.

The id and pid are validated before they reach the shell, and the fields are filled
in one pass, so nothing in a title is itself filled in.

- No command for that machine: WINDOW SWITCHING IS NOT SET UP ON THE HUB, or, when
  its `AGENT_CONTROL_FOCUS_COMMAND_<LABEL>` is set empty, WINDOW SWITCHING IS NOT SET
  UP FOR \<HOST>.
- Exit 0: the display shows WINDOW RAISED ON \<HOST>.
- Otherwise the display shows the command's own reason if it printed one on stderr as
  `agent-control: <reason>` (anything after ` — ` is dropped), else COULD NOT RAISE
  THE WINDOW. Exit 127 shows THE FOCUS COMMAND IS NOT INSTALLED ON \<HOST>.

`{state}` and `{title}` let a focus tool mark the window it raised as the row it came
from, for example outline it in the state's colour with the title.

For a GNOME desktop (Wayland or X11), `desktop/` in this repository provides such a
tool: `desktop/install.sh` installs a small GNOME Shell extension (under Wayland only
code inside gnome-shell may raise a window) and the helper the hub runs, which raises
the session's window and marks it that way. Install it on each machine with a GNOME
desktop, then set, once for all of them (a machine without it gets its own
`AGENT_CONTROL_FOCUS_COMMAND_<LABEL>`):

    AGENT_CONTROL_FOCUS_COMMAND='$HOME/.local/bin/agent-control-window raise {pid} --highlight {state} {title}'

See [desktop/README.md](../desktop/README.md) for the steps and what its messages mean.
On other desktops the command is yours to write. On X11, something like `wmctrl` or
`xdotool` can find the terminal from the pid's parent process; tmux users can
`tmux switch-client` to the pane running that pid.

## The "+" button: a new session

`agent_control/launch.py` is piped to `python3` on `AGENT_CONTROL_NEW_SESSION_HOST`,
like the probe. It reads the `Exec` line of the `.desktop` launcher named by
`AGENT_CONTROL_NEW_SESSION_LAUNCHER` and starts it as a transient systemd user
service (`systemd-run --user`), so the terminal gets the desktop session's
environment (display, session bus) rather than the SSH connection's, and outlives it.
It answers once the terminal has stayed up for a second; when it cannot (nobody
logged in at the desktop, no such launcher) it says why in one line, which the
display prints.

It needs a Linux desktop with a systemd user manager; without one it says "There is
no systemd user manager on \<host> to start the terminal in". The desktop counts as
there when `graphical-session.target` is active (GNOME, KDE Plasma). Desktops that
never start that target (XFCE, i3, sway or Hyprland started by hand) work too: the
display is then looked for in the user manager's environment, and else in one of the
user's running processes, whose session variables (`DISPLAY`, `WAYLAND_DISPLAY`,
`XAUTHORITY`, `DBUS_SESSION_BUS_ADDRESS` and the like) are passed to the terminal.

On a GNOME desktop, `desktop/install.sh` writes a launcher for this,
`agent-control-new`: a terminal running `claude`, raised and marked like a tapped
session's window ([desktop/README.md](../desktop/README.md)). Elsewhere,
`examples/claude-terminal.desktop` and `examples/claude-terminal.sh` are a starting
point.

## What is left to do

A session that has stopped (DONE, FAILED or NEEDS INPUT) gets a second line: what is
outstanding for you, e.g. "APPROVE GIT PUSH ORIGIN MAIN" or "NOTHING - ALL TESTS
PASS". For a turn you interrupted it says what the session needs to hear from you
("SAY WHETHER TO RERUN THE MIGRATION"), never NOTHING; that turn keeps the prompt
that started it and the tool call you stopped. The probe sends the session's last
turn, read from its transcript; if Claude Code has compacted the session since (it
does so to sessions left idle), that is still the turn before the compaction, not its
summary. The hub puts each new turn once to `claude -p --model haiku` (thinking,
tools and MCP off, run in an empty directory, `~/.cache/agent-control/todo`) and
keeps the answer. That is one short call on your Claude plan per finished turn. A
line that starts with NOTHING dims the row. The hub's own `claude -p` runs are left
off the display.

## Usage gauges

The ring gauges show how much of the Claude plan's allowance windows is used. The
hub does not fetch this itself: it reads two series from a Prometheus server, as
published by an exporter you run:

    claude_allowance_used_percent{window="seven_day"}     # percent used, one series per window
    claude_usage_last_fetch_timestamp_seconds             # when the exporter last fetched (epoch seconds)

A figure older than 30 minutes is dropped rather than shown. With
`AGENT_CONTROL_PROMETHEUS` unset there are no gauges, and the rest works the same.

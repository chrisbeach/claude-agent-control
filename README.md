# Agent Control

[![CI](https://github.com/chrisbeach/claude-agent-control/actions/workflows/ci.yml/badge.svg)](https://github.com/chrisbeach/claude-agent-control/actions/workflows/ci.yml)

A desk display of every Claude Code session on your machines: which are working, which
are waiting for you, and which have finished. Tap a session to bring its terminal to the
front; tap **+** to start a new one.

It runs on a **[Waveshare ESP32-S3-Touch-LCD-7](https://link.amazon/B098TS2q7)** in an
LCARS-inspired style, fed by a small hub that polls `claude agents --json` on each machine.

[Demo here](https://chrisbeach.co.uk/agent-control/)

<sub>The board links in this README are Amazon affiliate links: as an Amazon Associate
I earn from qualifying purchases.</sub>

![Agent Control: two sessions working, three done, one idle](docs/screenshots/calm.gif)

<table>
<tr>
<td width="50%"><img src="docs/screenshots/mixed.gif" width="100%" alt="A session needs input: its pill pulses and the elbows turn amber"></td>
<td width="50%"><img src="docs/screenshots/tap.gif" width="100%" alt="A row is tapped: it is highlighted, says OPENING, then that the window was raised"></td>
</tr>
<tr>
<td width="50%" valign="top"><strong>Needs input</strong>: the session goes to the top and the frame turns amber.</td>
<td width="50%" valign="top"><strong>Tap a row</strong> to raise that session's terminal.</td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/hosts.gif" width="100%" alt="Machines in the left-hand leg are tapped in turn: each lists only its sessions, and a second tap lists them all again"></td>
<td width="50%"><img src="docs/screenshots/new.gif" width="100%" alt="The plus button is tapped: it pulses while the session opens, then says it opened"></td>
</tr>
<tr>
<td width="50%" valign="top"><strong>Tap a machine</strong> to filter to its sessions.</td>
<td width="50%" valign="top"><strong>+</strong> opens a new session.</td>
</tr>
</table>

<sub>Recorded from the simulator in `firmware/sim`, which runs the firmware's own UI code.</sub>

## Features

- Sessions listed by title, waiting ones first, with state, time in state and tokens
- Tap on a session to bring it into focus on its host
- A one-line "left for you to do" under each finished or waiting session (Claude Haiku)
- Counts per state and per machine; how much of your Claude plan is used; optional status LEDs
- Backlight sleeps 30 minutes after everything is idle; a touch wakes it

## How it works

![The display long-polls the hub for sessions and sends taps back; the hub runs a probe on each machine, as a child process on its own and over SSH on the others, and runs a tap's command on the session's machine (agent-control-window on a GNOME desktop)](docs/how-it-works.svg)

- **[`hub/`](hub/README.md)** (Python): probes each machine every 3 s, locally or over
  SSH (nothing installed remotely but an optional hook), and long-polls the results to the display.
- **[`firmware/`](firmware/README.md)** (ESP-IDF + LVGL): draws the screen, sends taps to
  the hub, updates over Wi-Fi.
- **[`desktop/`](desktop/README.md)** (optional): GNOME extension that raises and marks
  a session's window, and a launcher for **+**.

## Install

You need:

- The board, a USB-C data cable and 2.4 GHz Wi-Fi with a WPA2 or WPA3 password
- An always-on Linux or Mac for the hub (Python 3.10+), with key-based SSH to the other
  machines. Windows is not supported.
- Claude Code 2.1.162+ on every machine shown, and `python3` 3.8+ on the others

```bash
git clone https://github.com/chrisbeach/claude-agent-control.git ~/claude-agent-control
~/claude-agent-control/install.sh
```

It asks which machines to show, sets up the hub on this one as a service, offers to add a
[hook](hub/README.md#the-claude-code-hook) to Claude Code's settings and flashes the board
over USB: use its socket marked `USB`, not `UART1`. Unplug and replug the board
afterwards, then choose your Wi-Fi on its screen:

![Setting up the board: a network is tapped in the list, its password typed on the on-screen keyboard, and JOIN tapped](docs/screenshots/setup.gif)

No toolchain? Flash the board from the
[browser](https://chrisbeach.github.io/claude-agent-control/flash/) (Chrome or Edge) and
choose its Wi-Fi first. `install.sh` then finds it on your network and connects it to the hub.

`install.sh` is safe to re-run; `--help` lists the options (`hub` or `firmware` only,
`--yes`, `--no-flash`).

Manual steps: [hub](hub/README.md#install-and-run), [firmware](firmware/README.md#build-and-flash).

## Updating and settings

```bash
cd ~/claude-agent-control && git pull
./install.sh hub                       # update and restart the hub
cd firmware && ./pio run -t ota        # flash over Wi-Fi
```

To remove it, see [hub/README.md](hub/README.md#removing-it).

A firmware that can't reach the hub within 10 minutes rolls back.

Change settings at `http://agent-display.local/` or with `tools/board_settings.py push`.
If the board can't join its Wi-Fi within a minute of starting, it lists the networks again.
Details: [firmware/README.md](firmware/README.md#settings-and-setup-mode).

## Troubleshooting

| Screen | Fix |
|---|---|
| Black, backlight on, after USB flash | Unplug and replug. |
| (The installer or browser finds no board) | Use the socket marked `USB`, not `UART1`, and a data cable. Still nothing? Hold **BOOT** while you plug it in, then let go. |
| Picture upside down | Change **Screen orientation** on the board's page, `http://agent-display.local/`. |
| CHOOSE YOUR WI-FI NETWORK | Tap yours. Not listed? It must be 2.4 GHz with a WPA2 or WPA3 password; for a hidden one, [use a phone](firmware/README.md#settings-and-setup-mode). |
| SETUP: OPEN HTTP://… | Run `./install.sh` on the hub's machine, or open that page and enter the hub's address and key. |
| NO LINK TO THE HUB | Wrong hub address, hub not running, or port 8767 blocked. |
| WRONG DEVICE KEY | Give the board the hub's key on its settings page. |
| A machine shows OFF | `curl http://<hub>:8767/healthz` says why, in ssh's own words. |
| WINDOW SWITCHING IS NOT SET UP | Set `AGENT_CONTROL_FOCUS_COMMAND` (see below). |
| A waiting row says only INPUT NEEDED or PERMISSION PROMPT | Add the [hook](hub/README.md#the-claude-code-hook) on that machine: `python3 hub/agent_control/claude_hook.py`. |

## Optional extras

None of these is needed. On GNOME, `install.sh` offers to set up the first two. The settings
go in `hub/.env`; see [hub/README.md](hub/README.md).

- **Tap raises the window**: `AGENT_CONTROL_FOCUS_COMMAND`. On GNOME,
  `install.sh` offers [one](desktop/README.md) that also marks the window:

  ![Three Claude Code terminals on a GNOME desktop, each raised by a tap and outlined in its state's colour](docs/screenshots/desktop.gif)

- **+ opens a session**: `AGENT_CONTROL_NEW_SESSION_HOST` and `_LAUNCHER`.
- **[To-do lines](hub/README.md#to-do-lines)**: on by default; `AGENT_CONTROL_CLAUDE=` turns them off.
- **[Usage gauges](hub/README.md#usage-gauges)**: on by default, for a Claude plan; `AGENT_CONTROL_USAGE_WINDOWS` picks them.
- **Status LEDs** above the screen, one per count: [parts, wiring and settings](firmware/README.md#optional-status-leds).
- **Screen off with your monitors**: `POST /screen?on=0` on the board.

## Security

Everything uses a shared device key over **plain HTTP**: keep it on a trusted network.
The key grants access to session titles, raising windows, opening sessions and flashing
the board. `/healthz` and `/metrics` are open unless `AGENT_CONTROL_PROTECT_STATUS=1`.

The to-do lines send the end of each stopped session's last turn, from every machine shown,
to Claude under the hub machine's login. If those machines belong to different accounts
(work and home, say), turn them off with `AGENT_CONTROL_CLAUDE=`.

The setup network has no password, and a board with no key yet accepts the first save.
To avoid that, put the settings in `secrets.ini` before flashing.

## Licence

Bugs and changes: [CONTRIBUTING.md](CONTRIBUTING.md). Vulnerabilities: [SECURITY.md](SECURITY.md).

Apache License 2.0; see [LICENSE](LICENSE). The bundled Antonio font is under the
SIL Open Font License 1.1 ([firmware/shared/fonts/OFL.txt](firmware/shared/fonts/OFL.txt)).
LCARS is the fictional computer interface of *Star Trek*; this is a fan-style homage,
not affiliated with or endorsed by its owners.

# Agent Control

[![CI](https://github.com/chrisbeach/claude-agent-control/actions/workflows/ci.yml/badge.svg)](https://github.com/chrisbeach/claude-agent-control/actions/workflows/ci.yml)

A desk display of every Claude Code session running on your machines, so you can see
at a glance which ones are working, which are waiting for you, and which have
finished and want their result checked. Tap a session to bring its terminal window
to the front; tap **+** to start a new one.

It runs on a **[Waveshare ESP32-S3-Touch-LCD-7](https://link.amazon/B098TS2q7)** (a 7"
800×480 touch screen with an ESP32-S3 on the back) in an LCARS-inspired style, fed by a
small hub that watches the sessions on each of your machines with `claude agents --json`.

<sub>The board links in this README are Amazon affiliate links: as an Amazon Associate
I earn from qualifying purchases.</sub>

![Agent Control: two sessions working, three done, one idle](docs/screenshots/calm.gif)

<table>
<tr>
<td width="50%"><img src="docs/screenshots/mixed.gif" width="100%" alt="A session needs input: its pill pulses and the elbows turn amber"></td>
<td width="50%"><img src="docs/screenshots/tap.gif" width="100%" alt="A row is tapped: it is highlighted, says OPENING, then that the window was raised"></td>
</tr>
<tr>
<td width="50%" valign="top"><strong>Needs input</strong>: the session waiting on a permission prompt goes to the top and its pill pulses; the frame turns amber. Under each finished session, a line of what is left for you to do.</td>
<td width="50%" valign="top"><strong>Tap a row</strong> and the hub raises that session's terminal window on its machine; the row says so, then goes back to normal.</td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/hosts.gif" width="100%" alt="Machines in the left-hand leg are tapped in turn: each lists only its sessions, and a second tap lists them all again"></td>
<td width="50%"><img src="docs/screenshots/new.gif" width="100%" alt="The plus button is tapped: it pulses while the session opens, then says it opened"></td>
</tr>
<tr>
<td width="50%" valign="top"><strong>Tap a machine</strong> in the left-hand leg to list only its sessions; tap it again to list them all.</td>
<td width="50%" valign="top"><strong>+</strong> opens a new Claude Code session on your desktop.</td>
</tr>
</table>

These animations come from the simulator in `firmware/sim`, which compiles the
firmware's own UI code on the desktop and taps it through a simulated touch screen,
so they are what the panel shows; the white circle marks where the finger touched.

## What it shows

- **One row per live session**: its state, how long it has been in that state, the
  tokens it has used, its title and machine. Sessions waiting for you come first (a
  permission prompt, a question, or a turn you stopped with Esc), then finished ones
  (latest first), then those working, then new sessions nobody has used yet.
- **What is left for you to do**: for a finished or waiting session, a one-line
  summary of what it needs from you ("APPROVE GIT PUSH ORIGIN MAIN"), written by
  Claude Haiku from the session's last turn. Rows with nothing for you to do are
  dimmed.
- Titles are shown in plain ASCII capitals, as the display's font is Latin only: a
  title in another script shows as the session's name, or UNTITLED.
- **Counts** of sessions needing input, working and done (a count at zero is dimmed,
  so the ones that matter stand out); a block per machine with its count (OFF when
  unreachable); optional ring gauges for the Claude plan's usage (WEEK, FABLE, 5H).
- The backlight stays on while anything is working, waiting or done, and turns off
  30 minutes after that; a touch wakes it. The panel can also be switched off and on
  with your monitors (see [Optional extras](#optional-extras)).
- Optional: three WS2812B LEDs above the screen that light up with the three counts.

## How it works

![The display long-polls the hub for sessions and sends taps back; the hub runs a probe on each machine, as a child process on its own and over SSH on the others, and runs a tap's command on the session's machine (agent-control-window on a GNOME desktop)](docs/how-it-works.svg)

- **`hub/`** (Python): runs a small probe on each machine every 3 seconds: locally
  for its own machine, over SSH for the others (the probe script is piped to their
  `python3`, nothing is installed there). It merges the results and serves them to the
  display, holding each request until something changes. See [hub/README.md](hub/README.md).
- **`firmware/`** (C, ESP-IDF + LVGL, built with PlatformIO): draws the screen, sends
  taps back to the hub, updates itself over Wi-Fi. See [firmware/README.md](firmware/README.md).
- **`desktop/`** (a GNOME Shell extension and a Python helper; optional): for a
  machine with a GNOME desktop, the command a tap runs there, which brings the
  session's terminal window to the front and marks it, and a launcher for the **+**.
  See [desktop/README.md](desktop/README.md).

The display only holds a shared device key; it never talks to your machines or to
Anthropic directly.

## Setting it up with a new Waveshare board

### What you need

- A **[Waveshare ESP32-S3-Touch-LCD-7](https://link.amazon/B098TS2q7)** (800×480; the
  plain "7" model, whose pins this firmware uses) and a USB-C data cable.
- A **2.4 GHz Wi-Fi network** (the ESP32-S3 has no 5 GHz radio).
- A Linux machine that is on whenever you want the display working, to run the hub
  (a Mac will do, with the caveats in [hub/README.md](hub/README.md#install-and-run)).
  It needs Python 3.10+ and the Claude Code CLI, and SSH access (key-based, no
  prompt) to each other machine you want shown.
- **Claude Code** on every machine you want shown, recent enough to have
  `claude agents --json` (run it: it should print a JSON array). Each of the other
  machines also needs a `python3` at 3.8 or later for the hub's probe (a Mac's own
  3.9 will do), and nothing else. A Mac can be one of them: its sessions are shown
  like any other machine's, but nothing in this repository raises a window or opens a
  session on macOS (see [hub/README.md](hub/README.md#install-and-run)).
- A computer to build and flash the firmware from, over USB: Linux or macOS, with
  `git` and a `python3` (3.8 or later).
  It can be the same machine. The firmware is built with **PlatformIO**, which
  `install.sh` installs there.

### Install

On the always-on machine, with the board plugged into it by USB:

```bash
git clone https://github.com/chrisbeach/claude-agent-control.git ~/claude-agent-control
~/claude-agent-control/install.sh
```

`install.sh` asks a few questions (which machines to show, your Wi-Fi name and
password, the time zone) and does the rest:

1. **The hub**: its Python packages in `hub/.venv`, a device key (the secret the hub
   and the display share), `hub/.env`, a check that `ssh` reaches each other machine
   and finds a `python3` at 3.8 or later there, and a systemd user service (on a Mac,
   a LaunchAgent) that keeps the hub running. It ends by listing each machine and the
   sessions the hub sees there.
2. **The firmware**: PlatformIO, `firmware/secrets.ini` from your answers, the build
   (the first one downloads about 2 GB of ESP-IDF and compilers and takes several
   minutes), and the flash over USB. When it has flashed, **unplug the board and plug
   it back in**: it should show JOINING WI-FI, then CONTACTING THE HUB, then your
   sessions.

If the board is plugged into a different computer from the hub's, run the two halves
where they belong: `./install.sh hub` on the always-on machine, then
`./install.sh firmware` on the other, which asks for the hub's address and device key.

Things to know about it:

- **It is safe to run again**, for instance after a `git pull`: an existing device
  key, `hub/.env` and `firmware/secrets.ini` are kept, never overwritten. To be asked
  the firmware questions again, delete `firmware/secrets.ini` (a setting already
  changed on the board itself stays as the board has it: see
  [Changing its settings](#changing-its-settings-and-setup-mode)).
- **The hub's address** it gives the board is `http://<this machine>.local:8767` when
  this machine answers to that name over mDNS (a Mac always does; Linux while
  `avahi-daemon` runs), which still works after the router hands it a new IP address.
  Otherwise it is this machine's LAN IP, which should then stay the same (a DHCP
  reservation on your router is safest).
- **The time zone** is `auto` unless you give one: the board's clock then follows the
  hub's machine.
- **It does not use sudo**, with one exception it asks about first: on Linux, if you
  may not write to the board's serial port, PlatformIO's udev rules. Where something
  else needs root (a missing package, a firewall port), it prints the command for
  your distribution and leaves it to you.
- **Python**: for the hub it takes the first `python3` or `python3.N` at 3.10 or
  later, on your `PATH` or where Homebrew puts one, so a default `python3` that is
  too old (a Mac's own is 3.9) is no obstacle. PlatformIO runs on a Python from 3.10
  to 3.14, the versions the ESP32 platform's packages are built for: one of yours if
  you have one, and otherwise one downloaded into PlatformIO's directory, so for the
  firmware a `python3` that is older (a Mac's own) or newer (3.15) will do. On
  Debian and Ubuntu neither half needs the `python3-venv` package.
- **PlatformIO** goes into a directory of its own,
  `~/.local/share/agent-control/platformio`, at the core version this is tested
  with, so a PlatformIO you already have is neither used nor touched. `firmware/pio`
  runs it: after `install.sh`, type `./pio` wherever these pages say `pio`. (Your own
  PlatformIO builds the firmware too, if its core is 6.2 or later:
  [firmware/README.md](firmware/README.md#build-and-flash) has what that changes in it.)
- **Wi-Fi names and passwords** can have any character in them. What the board could
  not use (a password of under 8 characters, a hub address that is not one) is turned
  down with the reason, by the script and again by every build.
- **No systemd user session** (a container, WSL without systemd): the hub is set up
  but not started; the script prints the command to run, to keep running in whatever
  way suits the machine.
- **On a Mac** it offers the firmware only, unless you ask for the hub
  (`./install.sh hub`). The hub is then a LaunchAgent, which runs only while someone
  is logged in at the Mac (turn on automatic login for a hub that is always on), and
  logs to `~/Library/Logs/agent-control/hub.log`. Keep the checkout out of
  `~/Documents`, `~/Desktop` and `~/Downloads`, which macOS's privacy protection may
  stop it reading.
- **Unattended**: `--yes` takes the default answer to every yes/no question, and each
  answer can be given in the environment (`AC_HOSTS`, `AC_WIFI_SSID`,
  `AC_WIFI_PASSWORD` and the rest: `./install.sh --help` lists them).
- **No board yet**: `./install.sh firmware --no-flash` stops at the finished build.

The hub half has been run on Ubuntu 22.04 to 26.04, Debian 12, Fedora, Arch, Alpine,
openSUSE Leap and macOS (Apple Silicon); the firmware half, up to the finished
build, from nothing on Ubuntu 22.04 to 26.04, Debian 12, Fedora 45 (Python 3.15), Arch
and macOS (Apple Silicon), with and without another PlatformIO there, and from a
machine whose only Python is 3.9.

A GitHub Action ([ci.yml](.github/workflows/ci.yml)) does it all again, from nothing,
on every push and every Monday, so that a change upstream (PlatformIO, the ESP32
platform, a distribution's Python) is caught there: the hub's tests, the probe's on
Python 3.8 and 3.9, the desktop helper's, the hub half on Ubuntu started by systemd
and on macOS started by launchd, the firmware half up to the finished build on
Ubuntu (x86-64 and ARM), macOS, Debian, Fedora and Arch, and the simulator's tests
and screenshots. The badge at the top of this page is its latest result.

<details>
<summary><strong>Manual installation</strong>: the same steps, by hand</summary>

#### 1. Start the hub

On the always-on machine (not the Waveshare):

```bash
git clone https://github.com/chrisbeach/claude-agent-control.git ~/claude-agent-control
cd ~/claude-agent-control/hub
python3 -m venv .venv                  # Debian/Ubuntu: sudo apt install python3-venv first
.venv/bin/pip install -r requirements.txt

# the shared secret between the hub and the display
mkdir -p ~/.config/agent-control
python3 -c "import secrets; print(secrets.token_urlsafe(24))" > ~/.config/agent-control/device_key
chmod 600 ~/.config/agent-control/device_key

cp .env.example .env
```

Edit `.env`: set `AGENT_CONTROL_HOSTS` to the machines to show, in the order you want
their blocks on the screen, e.g. `AGENT_CONTROL_HOSTS=devbox,laptop` (the hub's own
machine is read directly; for each of the others, `ssh <name> true` must work without
a prompt, and `ssh <name> python3 -V` must say 3.8 or later). To show a machine under
another label than its ssh name, write `LABEL=target`:
`AGENT_CONTROL_HOSTS=DEVBOX=local,LAPTOP=me@laptop.lan`. The other settings (the **+**
button, tap-to-raise, usage gauges) can wait. A setting the hub cannot use stops it
with `agent-control cannot start: <reason>`.

```bash
./run.sh
```

From a second terminal, check that it sees your sessions:

```bash
curl -s localhost:8767/healthz
curl -s -H "Authorization: Bearer $(cat ~/.config/agent-control/device_key)" localhost:8767/api/fleet
```

To keep it running, install the systemd user unit in `hub/examples/agent-control.service`
(on a Mac, the LaunchAgent in `hub/examples/io.github.chrisbeach.agent-control.plist`;
instructions are in each file). If the machine has a firewall, open TCP port 8767 to
the display.

#### 2. Install PlatformIO

On the computer you will flash from:

```bash
python3 -m venv ~/.platformio/penv          # Python 3.10 to 3.14; git is needed too
~/.platformio/penv/bin/pip install pioarduino
ln -s ~/.platformio/penv/bin/pio ~/.local/bin/pio    # or any directory on your PATH
```

That is pioarduino's build of PlatformIO core, which the firmware's platform is made
for. A PlatformIO you already have will do instead, if `pio --version` says 6.2 or
later (under an older core, the build stops and says the platform is not compatible
with it). On Linux, let your user open the board's serial port, then log out and
back in:

```bash
sudo usermod -aG dialout "$USER"
curl -fsSL https://raw.githubusercontent.com/platformio/platformio-core/develop/platformio/assets/system/99-platformio-udev.rules \
    | sudo tee /etc/udev/rules.d/99-platformio-udev.rules
sudo udevadm control --reload-rules && sudo udevadm trigger
```

#### 3. Configure the firmware

```bash
cd ~/claude-agent-control/firmware
cp secrets.ini.example secrets.ini
```

Fill in `secrets.ini`:

- `wifi_ssid`, `wifi_password`: your 2.4 GHz network, typed as they are, with no
  quotes around them and nothing escaped.
- `hub_url`: `http://<the hub machine's LAN IP>:8767`, with a fixed IP (a DHCP
  reservation on your router), or `http://<its name>.local:8767` when that machine
  answers mDNS (a Mac does; Linux with `avahi-daemon` running).
- `device_key`: the contents of `~/.config/agent-control/device_key` on the hub machine.
- `hostname`: the board's network name; `agent-display` is fine for one board.
- `timezone`: `auto` (the default) follows the hub's machine; a POSIX TZ string
  (examples in the file) sets one of its own.
- `rotate_180 = 1` if your case or stand holds the board upside down.

The Wi-Fi name and password, `hub_url` and `device_key` may be left empty: the board
then asks for them on its own page, in [setup mode](#changing-its-settings-and-setup-mode).

#### 4. Flash it over USB

Plug the board into your computer. It should appear as an Espressif USB JTAG/serial
device (`lsusb` shows `303a:1001`), on `/dev/ttyACM0` on Linux or
`/dev/cu.usbmodem*` on macOS. Then:

```bash
pio run -t upload                          # the first build also downloads ESP-IDF, LVGL and friends
# if it picks the wrong port: pio run -t upload --upload-port /dev/ttyACM0
```

When the upload finishes, **unplug the board and plug it back in** (after a USB flash
the chip can stay in its ROM download mode: backlight on, screen black). It should
then show JOINING WI-FI, then CONTACTING THE HUB, then your sessions. To watch its
log over USB: `pio device monitor`.

</details>

### Or flash a release from the browser

Without a toolchain: open the [browser flasher](https://chrisbeach.github.io/claude-agent-control/flash/)
in Chrome or Edge on a computer, plug the board in by USB and press Install. It writes
the latest release's generic image, which holds no Wi-Fi, hub or key. Unplug the board
and plug it back in: it shows SETUP, and the rest is done from a phone, as
[setup mode](#changing-its-settings-and-setup-mode) describes. The hub still needs
`./install.sh hub` (or the manual installation above, by hand) on the always-on
machine, for the device key to give the board. An install from the flasher starts the
board from scratch, settings included; later updates go over Wi-Fi with the release's
`agent-control-<version>-ota.bin` (`firmware/tools/ota_push.py`).

### Check it, and update it over Wi-Fi from now on

```bash
curl -s http://agent-display.local/status         # build, IP, uptime
cd ~/claude-agent-control/firmware
./pio run -t ota                                   # build and push a new firmware over Wi-Fi
OTA_HOST=192.168.1.50 ./pio run -t ota             # if .local names do not resolve on your network
```

(`./pio` is the PlatformIO that `install.sh` set up; with one you installed by hand,
it is plain `pio`.)

A new firmware that cannot reach the hub within 10 minutes rolls itself back to the
previous one, so a bad build cannot leave the board stranded once it has been flashed
over USB with a working one.

### Changing its settings, and setup mode

`secrets.ini` holds only the settings a newly flashed board starts with. Each can be
changed later without a rebuild, and what is changed that way is kept on the board and
wins over what was compiled in:

- **On its own page**, `http://agent-display.local/` in a browser: the Wi-Fi network
  and password, the hub's address and device key, the time zone and the board's name.
  A field left empty stays as it is. Once the board has a device key, the page shows
  none of its settings and changes nothing without that key.
- **From a terminal**, any setting in `secrets.ini`:

  ```bash
  cd ~/claude-agent-control/firmware
  python3 tools/board_settings.py push --host agent-display.local --restart wifi_ssid=NewNetwork wifi_password=NewPassword
  ```

  The key it sends is `--key`, else `$DEVICE_KEY`, else the one in `secrets.ini`.

A new time zone takes effect at once, and so does a new device key for the board's own
pages; the rest at the board's next restart, which the page sets off by itself and
`--restart` asks for. Because the board's own settings win, a reflash with a changed
`secrets.ini` leaves a setting the board already holds as it is. To clear everything the board holds, erase it over USB as it is flashed:
`./pio run -t erase_upload` in `firmware/`. It then starts from `secrets.ini` again.

**Setup mode.** When the board has no Wi-Fi network to join, or has not joined it
within a minute of starting, it opens a Wi-Fi network of its own, with no password,
AGENT-CONTROL-\<4 hex digits>, and says so:

![The screen in setup mode: SETUP, JOIN WI-FI AGENT-CONTROL-1A2B, THEN OPEN 192.168.4.1](docs/screenshots/setup.png)

Join it from a phone or laptop. The settings page usually opens by itself, as a
hotel's sign-in page does; if not, open `http://192.168.4.1/`. Save, and the board
restarts and joins your network. It goes on trying that network all the while, and
closes its own as soon as it is on it. It opens it only when it has not been on its
Wi-Fi since it started: to reach it on a board that lost its network later, restart
the board.

So a board flashed with the Wi-Fi, `hub_url` and `device_key` left empty starts in
setup mode and is given all four there. Once it is on Wi-Fi without a hub address or
device key, its screen gives the address of its page to give it them.

### If something is wrong

| The screen shows | Likely cause |
|---|---|
| Black screen, backlight on, after a USB flash | ROM download mode: unplug and replug the board. |
| JOINING WI-FI, then SETUP: JOIN WI-FI AGENT-CONTROL-… | It could not join its Wi-Fi within a minute: a wrong name or password, or a 5 GHz-only network. Join the network it names and put them right on the page that opens: see [setup mode](#changing-its-settings-and-setup-mode). |
| SETUP: OPEN HTTP://\<ADDRESS>/ TO GIVE IT THE HUB'S ADDRESS AND DEVICE KEY | It is on Wi-Fi, but has no hub address or no device key: open that page and give it them. |
| CONTACTING THE HUB, then NO LINK TO THE HUB | The hub's address is wrong (a `.local` name only works while that machine answers mDNS), the hub is not running, or a firewall blocks port 8767. A setting it cannot use stops the hub: its log says `agent-control cannot start: <reason>`. |
| HUB ERROR: WRONG DEVICE KEY | The board's device key does not match the hub's key file: give it the hub's on its page (which then restarts it) or with `board_settings.py push --restart`. |
| Its page, `board_settings.py push` or `pio run -t ota` refuses the device key | The board holds another key than the one given: the one it was flashed with, or the last one saved on its page or pushed. `pio run -t ota` sends `$DEVICE_KEY` when it is set, else `secrets.ini`'s. If no key you have works, `./pio run -t erase_upload` over USB clears what the board holds. |
| Nothing: it is dark, and a touch does not wake it | If the board still answers `curl -s http://agent-display.local/status`, it may have been switched off with `/screen?on=0` (`GET /screen` then says `off`, and `/status` says `"backlight": false`): `POST /screen?on=1`, or a restart, switches it back on. See [Optional extras](#optional-extras). |
| A machine's block says OFF | The hub cannot run `ssh <name>` non-interactively, its `python3` is older than 3.8, or `claude` is not found there: see `curl localhost:8767/healthz` on the hub. |
| Tapping a row says WINDOW SWITCHING IS NOT SET UP ON THE HUB | Expected until you set `AGENT_CONTROL_FOCUS_COMMAND`: for a GNOME desktop, see [desktop/README.md](desktop/README.md) (its own table covers the messages after that); otherwise see [Optional extras](#optional-extras). |
| Tapping a row says WINDOW SWITCHING IS NOT SET UP FOR \<HOST> | That machine's `AGENT_CONTROL_FOCUS_COMMAND_<LABEL>` is set empty. |

## Optional extras

All but the last two are hub settings in `hub/.env` (restart the hub after changing
them); details in [hub/README.md](hub/README.md).

- **+ opens a new session**: set `AGENT_CONTROL_NEW_SESSION_HOST` and
  `AGENT_CONTROL_NEW_SESSION_LAUNCHER` to a machine with a Linux desktop (and a
  systemd user manager) and a `.desktop` launcher there that opens a terminal running
  `claude`. On a GNOME desktop, `desktop/install.sh` writes one, `agent-control-new`,
  whose terminal is raised and marked as it opens; elsewhere,
  `hub/examples/claude-terminal.desktop` is a starting point.
- **Tap raises the window**: set `AGENT_CONTROL_FOCUS_COMMAND` to a command that
  brings a session's terminal to the front, given its session id or process id (and
  the row's state and title, if it uses them). On a GNOME desktop (Wayland or X11),
  `desktop/install.sh` installs one that raises the window and marks it in the colour
  of the session's state, with its title: see [desktop/README.md](desktop/README.md).
  On other desktops the command is yours to write (on X11, say, with `wmctrl` or
  `xdotool`; under tmux, `tmux switch-client`).
  `AGENT_CONTROL_FOCUS_COMMAND_<LABEL>` gives one machine a command of its own.

  ![Three Claude Code terminals on a GNOME desktop. Each tap on the display brings one to the front: two rings pulse out from it, then an outline and a tab with the session's title stay, green for done, amber for needs input, pale blue for working](docs/screenshots/desktop.gif)

  Three taps on a GNOME desktop: each window comes to the front and keeps a mark in
  its state's colour (green DONE, amber NEEDS INPUT, pale blue WORKING) until the
  focus moves on.
- **What's left to do lines** are on by default when the hub machine has the `claude`
  CLI: one short Claude Haiku call on your plan per finished turn. Set
  `AGENT_CONTROL_CLAUDE=` (empty) to turn them off.
- **Usage gauges**: point `AGENT_CONTROL_PROMETHEUS` at a Prometheus server that
  holds `claude_allowance_used_percent{window=...}` from an exporter of your own.
- **Status LEDs**: three WS2812B LEDs on the board's spare GPIO; see
  [firmware/README.md](firmware/README.md#optional-status-leds).
- **Off with your monitors**: the board's `/screen` page switches the panel off
  (backlight and LEDs dark, touches ignored) and back on, so a "screens off" button or
  script that darkens a room's monitors can darken the display too:

  ```bash
  curl -X POST -H "Authorization: Bearer <device key>" "http://agent-display.local/screen?on=0"
  ```

  `on=1` switches it back on, and so does a restart; sessions are still followed while
  it is off. See [firmware/README.md](firmware/README.md#over-the-air-updates-and-the-boards-own-pages).

## Security

The hub's API and the board's settings, update, screenshot, tap, screen and LED pages
are protected by the device key, sent as a bearer token over **plain HTTP**: keep both
on a network you trust. Anyone with the key can see your session titles, raise windows
and open sessions on your desktop, and change the board's settings or flash it. The
hub's `/healthz` and `/metrics` (machine names, session counts, probe errors) are open
unless `AGENT_CONTROL_PROTECT_STATUS=1`. Besides SSH to the machines you list, the hub only
runs `claude agents --json`, reads the sessions' transcripts, runs `claude -p` for the
to-do lines, your configured focus command and the launcher; session ids and process
ids are validated before they reach a shell.

The board's settings page (`/`) answers anyone who can reach it. Once the board has a
device key, the page shows none of its settings and changes nothing without the key.
Until then it shows the Wi-Fi name and hub address and takes the first save from
anyone, which in setup mode means anyone within Wi-Fi range. The setup network has no
password, so what is typed into the page over it, the Wi-Fi password and the device key
among it, crosses the air unencrypted. Set a board up that way where that does not
matter, or flash it with its settings in `secrets.ini`.

## Licence

Apache License 2.0; see [LICENSE](LICENSE). The bundled Antonio font is under the
SIL Open Font License 1.1 ([firmware/shared/fonts/OFL.txt](firmware/shared/fonts/OFL.txt)).
LCARS is the fictional computer interface of *Star Trek*; this is a fan-style homage,
not affiliated with or endorsed by its owners.

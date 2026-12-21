# Firmware

ESP-IDF + LVGL 9 firmware for the **[Waveshare ESP32-S3-Touch-LCD-7](https://link.amazon/B098TS2q7)**
(800×480 touch, ESP32-S3 N16R8). It long-polls the hub, so changes show within a second.

<sub>The board link is an Amazon affiliate link: as an Amazon Associate I earn from
qualifying purchases.</sub>

## What it shows

- **Header**: clock, counts (needs input, working, done), optional usage gauges.
- **List**: one row per session, needs-input first; state, time, tokens, title, machine
  and a to-do line. Rows with nothing for you are dimmed.
- **Elbows**: turn amber while anything needs input.
- **Leg**: one block per machine; tap to filter, tap again for all.
- **Tap a row** to raise its window; **+** opens a new session.
- **Backlight**: off 30 minutes after everything is idle; a touch wakes it.
- After 20 s without the hub, the list is cleared rather than left stale.

## Build and flash

`../install.sh firmware` installs PlatformIO, writes `secrets.ini`, builds and flashes,
through the board's socket marked `USB` (not `UART1`). The Wi-Fi is then chosen on the
screen, or built in with `AC_WIFI_SSID` and `AC_WIFI_PASSWORD` in the environment.
Afterwards `./pio` runs that PlatformIO. With your own PlatformIO (core 6.2+, Python
3.10–3.14):

    cp secrets.ini.example secrets.ini    # Wi-Fi, hub URL, device key, hostname, time zone
    pio run -t upload                     # first flash, over USB
    pio device monitor                    # logs
    pio run -t ota                        # later flashes, over Wi-Fi

The build checks `secrets.ini` and stops on a bad value. Leaving Wi-Fi, `hub_url` and
`device_key` empty builds a generic image that asks for them in setup mode.

If the screen stays black after a USB flash, unplug and replug the board.

## Settings and setup mode

`secrets.ini` values are only defaults: settings saved on the board win, and survive
OTA and `pio run -t upload`. Change them on the board's page, `http://agent-display.local/`,
or with:

    python3 tools/board_settings.py push --host agent-display.local --restart NAME=VALUE ...

The key is taken from `--key`, `$DEVICE_KEY` or `secrets.ini`. `timezone` applies at
once; most others after a restart. `pio run -t erase_upload` clears everything.

**Setup mode**: if the board has no Wi-Fi or can't join within 60 s of starting, its
screen lists the networks it can join (2.4 GHz, with a WPA2 or WPA3 password). Tap one and
type its password; it is stored once the board has joined.

![Setup mode: a network is tapped, its password typed on the on-screen keyboard, and JOIN tapped](../docs/screenshots/setup.gif)

Without a hub, the screen then gives the address of the board's settings page. Open it to
enter the hub's address and device key, or run `../install.sh` on the hub's machine, which
sends them.

Or from a phone, for a hidden network say: join the board's own open network,
`AGENT-CONTROL-XXXX`, and the settings page opens (or browse to `http://192.168.4.1/`).
Once the board has a device key, that page shows nothing and changes nothing without it.

## Over-the-air updates and the board's own pages

HTTP on port 80 at `<hostname>.local`. Everything except `/status` and `/` needs
`Authorization: Bearer <device key>`.

| | |
|---|---|
| `GET /status` | Build, IP, uptime, memory, touch and backlight state. |
| `GET /`, `POST /` | Settings page. |
| `GET /settings`, `POST /settings[?restart=1]` | Settings as JSON (secrets hidden). |
| `POST /ota` | Flash `firmware.bin`; images from other projects are refused. |
| `GET /screenshot` | Raw RGB565; `sim/render.py --raw shot.raw shot.png` converts it. |
| `POST /tap?row=N`, `POST /tap?new=1` | A real tap on a row or the **+**. |
| `POST /leds?c=RRGGBB,...` | Test the status LEDs. |
| `POST /screen?on=0` / `on=1` | Panel off/on, e.g. with your monitors. |

`pio run -t ota` builds, uploads and waits for the board to confirm the new image. Set
`OTA_HOST=<ip>` if `.local` doesn't resolve, or `DEVICE_KEY=<key>` if the board's key
differs from `secrets.ini`. A new image that can't reach the hub within 10 minutes rolls
back.

## Optional status LEDs

Three WS2812B LEDs mirror the counts (needs input pulses, working, done). Wire data to
GPIO 6 (the Sensor header's `AD` pin) and power from its 3V3/GND, then set
`leds_gpio = 6` (and `leds_reversed = 1` if needed). Mount them 16.5 mm apart above the
screen to sit over their counts.

## Releases

Pushing a `v*` tag builds a generic image and publishes it to a GitHub Release, plus the
browser flasher (`docs/flash/`) to GitHub Pages. In a fork, first set **Pages → Source:
GitHub Actions** and add a `v*` tag rule to the `github-pages` environment. Flashing from
the browser erases a board's saved settings.

## Simulator

    cd sim && make png        # screenshots
    cd sim && make gif        # the README's animations
    cd sim && make test       # tests of the shared code
    cd sim && make check-png  # screenshots against golden.sha256

A desktop build of the real UI code (`shared/`). Needs git, gcc, make and Pillow.
Scenes and demos are defined in `sim/render.py`; `SIM_SIZE=WxH` draws other sizes, and
`make golden` accepts an intended visual change.

## Layout

- `src/`: the ESP-IDF app: display and touch (`board.c`, `boards/`), Wi-Fi, fetching,
  the HTTP server and its pages, settings, setup mode, OTA, LEDs.
- `shared/`: code shared with the simulator: JSON parsing, the UI, and the rules for
  settings and setup.
- `sim/`: the simulator and its tests.
- `tools/`: settings checks, `board_settings.py`, the OTA uploader.

## Porting to another board

Add a header in `src/boards/` and a matching env in `platformio.ini`;
`src/boards/board_profile.h` lists the steps. Take pins and timings from the maker's
own demo for that exact board. Try other screen sizes in the simulator first
(`SIM_SIZE=1024x600 make png`).

## Hardware notes

Pins and timings follow Waveshare's ESP-IDF demo (`08_lvgl_Porting`). The backlight is
on/off only. If touch stops working, reseat the touch ribbon cable and restart; the
board keeps running without touch. If Wi-Fi or the pages fail after a long run, check
`free_internal` in `/status` (healthy: about 150 KB).

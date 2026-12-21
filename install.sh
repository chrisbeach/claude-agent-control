#!/usr/bin/env bash
# Sets up Agent Control: the hub on this machine, and the firmware on a Waveshare
# board plugged into it. Run it as yourself, not with sudo.
#
#   ./install.sh             the hub, then the display: one already on your Wi-Fi is connected to
#                            the hub; otherwise its firmware is built and flashed
#   ./install.sh hub         only the hub: on the machine that is always on
#   ./install.sh firmware    only the firmware: on the computer the board is plugged into
#   ./install.sh --yes ...   take the default answer to every yes/no question
#   ./install.sh --no-flash ...   build the firmware and stop there: no board needed
#
# It asks only for what it cannot find out (the Wi-Fi is chosen on the display's own screen)
# and keeps what is already there: a device key, hub/.env and firmware/secrets.ini are
# never overwritten, so it is safe to run again, for instance after a git pull.
# An answer, or a setting other than the default, can be given in the environment:
# AC_HOSTS, AC_WIFI_SSID, AC_WIFI_PASSWORD, AC_HUB_URL, AC_DEVICE_KEY, AC_HOSTNAME (the
# display's name), AC_TIMEZONE, AC_ROTATE_180 (0 or 1), AC_UPLOAD_PORT.
#
# Linux and macOS (bash 3.2 or later), any CPU PlatformIO has an ESP32 toolchain
# for. hub/README.md and firmware/README.md list the same steps by hand.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HUB="$HERE/hub"
FW="$HERE/firmware"
OS="$(uname -s)"
THIS="$(uname -n)"
THIS="${THIS%%.*}"   # this machine's name as the hub knows it
KEY_FILE_DEFAULT="$HOME/.config/agent-control/device_key"
DOCS="https://github.com/chrisbeach/claude-agent-control/blob/main"
BOARD_USB_ID="303A:1001"   # the ESP32-S3's own USB JTAG/serial device, on the board's socket marked USB
BOARD_UART_ID="1A86:55D3"  # the CH343 serial adapter on its other socket, marked UART1
PIO_CORE_VERSION=6.2.0.post1   # the PlatformIO core (pioarduino's) this is tested with; firmware/platformio.ini's platform needs 6.2 or later
PIO_PYTHONS='>=3.10,<3.15'      # the Pythons that the platform's own packages come ready-built for
PIO_HOME="${AGENT_CONTROL_PLATFORMIO:-$HOME/.local/share/agent-control/platformio}"   # as in firmware/pio

if [ -t 1 ]; then
    BOLD=$'\033[1m'; AMBER=$'\033[33m'; PLAIN=$'\033[0m'
else
    BOLD=""; AMBER=""; PLAIN=""
fi
step() { printf '\n%s%s%s\n' "$BOLD" "$*" "$PLAIN"; }
ok()   { printf '  %s\n' "$*"; }
warn() { printf '  %s! %s%s\n' "$AMBER" "$*" "$PLAIN" >&2; }
die()  { printf '\n%s\n' "$*" >&2; exit 1; }
usage() { sed -n '2,/^$/p' "$0" | sed 's/^# \{0,1\}//'; }

part=all
YES=0
FLASH=1
while [ $# -gt 0 ]; do
    case "$1" in
        hub|firmware) part="$1" ;;
        -y|--yes) YES=1 ;;
        --no-flash) FLASH=0 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
    shift
done
INTERACTIVE=0
if [ -t 0 ] && [ -t 1 ]; then INTERACTIVE=1; fi

# ask VAR "question" [default] [secret]: leaves the answer in VAR. A value already
# there (from the environment) is kept; with nobody to ask, the default is taken.
ask() {
    local var="$1" question="$2" default="${3:-}" secret="${4:-}" answer=""
    [ -z "${!var:-}" ] || return 0
    if [ "$INTERACTIVE" = 1 ]; then
        while true; do
            if [ -n "$secret" ]; then
                read -r -s -p "  $question: " answer
                echo
            else
                read -r -p "  $question${default:+ [$default]}: " answer
            fi
            answer="${answer:-$default}"
            [ -z "$answer" ] || break
            warn "This one is needed (Ctrl-C stops)."
        done
    else
        answer="$default"
        [ -n "$answer" ] || die "Nobody to ask for \"$question\": set $var in the environment, or run this in a terminal."
    fi
    printf -v "$var" '%s' "$answer"
}

# ask_setting VAR NAME "question" [default] [secret]: ask, for the firmware's setting NAME, again until
# the answer is one that it can be built with. An answer from the environment that is not one stops here.
ask_setting() {
    local var="$1" name="$2" wrong given="${!1:-}"
    while true; do
        ask "$var" "$3" "${4:-}" "${5:-}"
        wrong="$(printf '%s' "${!var}" | "$PY" "$FW/tools/board_settings.py" value "$name" 2>&1)" && return 0
        if [ -n "$given" ] || [ "$INTERACTIVE" = 0 ]; then die "$var will not do: $wrong."; fi
        warn "That will not do: $wrong."
        printf -v "$var" '%s' ""
    done
}

# confirm "question" y|n: asks, with that default; --yes or no terminal takes the default.
confirm() {
    local question="$1" default="$2" answer=""
    if [ "$YES" = 0 ] && [ "$INTERACTIVE" = 1 ]; then
        if [ "$default" = y ]; then
            read -r -p "  $question [Y/n] " answer
        else
            read -r -p "  $question [y/N] " answer
        fi
    fi
    case "${answer:-$default}" in [Yy]*) return 0 ;; *) return 1 ;; esac
}

# find_python N: the first python3 or python3.N at version 3.N or later: on PATH, then
# where Homebrew puts one (a Mac's own python3 is 3.9).
find_python() {
    local d p IFS=:
    for d in $PATH /opt/homebrew/bin /usr/local/bin; do
        for p in "$d"/python3 "$d"/python3.[0-9]*; do
            case "$p" in *-config) continue ;; esac
            if "$p" -c "import sys; sys.exit(sys.version_info < (3, $1))" 2>/dev/null; then
                printf '%s\n' "$p"
                return 0
            fi
        done
    done
    return 1
}

# How to get a newer Python (or $1, another package) on this kind of machine.
package_hint() {
    local what="${1:-}"
    if [ -z "$what" ] && command -v python3 >/dev/null 2>&1; then  # there is one, too old: "python3" would get the same again
        if command -v dnf >/dev/null 2>&1; then what=python3.12
        elif command -v zypper >/dev/null 2>&1; then what=python312
        elif command -v apt-get >/dev/null 2>&1; then
            echo "this release's own python3 is too old: upgrade it, or put a newer one on PATH, such as uv's (docs.astral.sh/uv): uv python install 3.12"
            return
        fi
    fi
    if [ "$OS" = Darwin ]; then echo "brew install ${what:-python}"
    elif command -v apt-get >/dev/null 2>&1; then echo "sudo apt install ${what:-python3}"
    elif command -v dnf >/dev/null 2>&1; then echo "sudo dnf install ${what:-python3}"
    elif command -v pacman >/dev/null 2>&1; then echo "sudo pacman -S ${what:-python}"
    elif command -v zypper >/dev/null 2>&1; then echo "sudo zypper install ${what:-python3}"
    elif command -v apk >/dev/null 2>&1; then echo "sudo apk add ${what:-python3}"
    else echo "install ${what:-Python} with your package manager"
    fi
}

# make_venv PYTHON DIR: a virtual environment. Debian and Ubuntu leave ensurepip to
# the python3-venv package; without it the venv is made bare and given pip's own
# zipapp, which venv_pip then runs.
make_venv() {
    local py="$1" dir="$2"
    rm -rf "$dir"
    if "$py" -c "import ensurepip" 2>/dev/null; then
        "$py" -m venv "$dir" || { rm -rf "$dir"; die "$py could not make a virtual environment in $dir (its message is above)."; }
    elif ! { "$py" -m venv --without-pip "$dir" \
        && "$py" -c "import sys, urllib.request; urllib.request.urlretrieve('https://bootstrap.pypa.io/pip/pip.pyz', sys.argv[1])" "$dir/pip.pyz" 2>/dev/null; }; then
        rm -rf "$dir"
        die "This Python has no pip to put in a virtual environment, and pip could not be downloaded from bootstrap.pypa.io in its place.
Either: $(package_hint python3-venv)
or check that this machine can reach https://bootstrap.pypa.io. Then run this again."
    fi
}
venv_pip() {
    local dir="$1"
    shift
    if [ -f "$dir/pip.pyz" ]; then
        "$dir/bin/python" "$dir/pip.pyz" "$@"
    else
        "$dir/bin/python" -m pip "$@"
    fi
}

# fetch URL [KEY]: the body on stdout, KEY sent as the bearer token.
# Exit 0 = answered, 4 = refused the key, 1 = no answer.
fetch() {
    "$PY" - "$@" <<'PY'
import sys, urllib.error, urllib.request
request = urllib.request.Request(sys.argv[1])
if len(sys.argv) > 2:
    request.add_header("Authorization", "Bearer " + sys.argv[2])
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # a LAN address: never by way of a proxy
try:
    sys.stdout.write(opener.open(request, timeout=4).read().decode("utf-8", "replace"))
except urllib.error.HTTPError as e:
    sys.exit(4 if e.code in (401, 403) else 1)
except Exception:
    sys.exit(1)
PY
}

# This machine's address on the LAN, as the board would reach it: the first global
# IPv4 address that is not a container bridge or a VPN tunnel.
lan_ip() {
    local ip="" nic
    if [ "$OS" = Darwin ]; then
        for nic in en0 en1 en2 en3; do
            ip="$(ipconfig getifaddr "$nic" 2>/dev/null)" && break
        done
    elif command -v ip >/dev/null 2>&1; then
        ip="$(ip -4 -o addr show scope global 2>/dev/null \
            | awk '$2 !~ /^(docker|podman|cni|br-|veth|virbr|vboxnet|vmnet|lxc|lxdbr|incusbr|tun|tap|wg|nordlynx|tailscale|zt)/ { sub(/\/.*/, "", $4); print $4; exit }')"
    fi
    if [ -z "$ip" ]; then  # whichever address the default route leaves from; nothing is sent
        ip="$("$PY" -c "
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.connect(('192.0.2.1', 9))
print(s.getsockname()[0])" 2>/dev/null || true)"
    fi
    printf '%s' "$ip"
}

# The name this machine answers to over mDNS (<name>.local), when it does: a Mac always; Linux
# while avahi-daemon runs. Empty when it does not.
mdns_name() {
    if [ "$OS" = Darwin ]; then
        scutil --get LocalHostName 2>/dev/null || printf '%s' "$THIS"   # what Bonjour answers to, which uname may not say
    elif command -v systemctl >/dev/null 2>&1 && systemctl is-active -q avahi-daemon 2>/dev/null; then
        printf '%s' "$THIS"
    fi
}

# The address the board should be given for a hub on this machine: its .local name when it has
# one, which the board resolves by mDNS and which outlives a new IP address from the router;
# else its address on the LAN.
hub_address() {
    local host
    host="$(mdns_name)"
    if [ -n "$host" ]; then host="$host.local"; else host="$(lan_ip)"; fi
    printf 'http://%s:%s' "$host" "$(hub_port)"
}

# ---------------------------------------------------------------- the hub

# A setting from hub/.env as run.sh will read it; empty when it is not set.
hub_setting() {
    [ -f "$HUB/.env" ] || return 0
    ( set +eu; set -a; . "$HUB/.env" >/dev/null 2>&1; printf '%s' "${!1:-}" )
}

# hub_set KEY [VALUE]: sets KEY in hub/.env, in place of its commented-out example
# line. Without a VALUE that example line is uncommented as it stands.
hub_set() {
    "$PY" - "$HUB/.env" "$@" <<'PY'
import re, sys
path, key = sys.argv[1:3]
lines = open(path).read().splitlines()
at = next((i for i, line in enumerate(lines) if re.match(r"#?\s*%s=" % re.escape(key), line)), None)
if len(sys.argv) > 3:
    new = "%s=%s" % (key, sys.argv[3])
elif at is not None:
    new = lines[at].lstrip("#").lstrip()
else:
    sys.exit("no example line for %s in %s" % (key, path))
if at is None:
    lines.append(new)
else:
    lines[at] = new
open(path, "w").write("\n".join(lines) + "\n")
PY
}

# The device key of a hub set up on this machine; empty when there is none.
local_device_key() {
    local key file
    key="$(hub_setting AGENT_CONTROL_DEVICE_KEY)"
    if [ -z "$key" ]; then
        file="$(hub_setting AGENT_CONTROL_DEVICE_KEY_FILE)"
        key="$(cat "${file:-$KEY_FILE_DEFAULT}" 2>/dev/null || true)"
    fi
    printf '%s' "$key"
}

hub_port() {
    local port
    port="$(hub_setting AGENT_CONTROL_PORT)"
    printf '%s' "${port:-8767}"
}

# The hub's own address for a check from this machine.
hub_local_url() {
    local bind
    bind="$(hub_setting AGENT_CONTROL_BIND)"
    case "$bind" in ""|0.0.0.0) bind=127.0.0.1 ;; esac
    printf 'http://%s:%s' "$bind" "$(hub_port)"
}

# Waits for the hub to answer and for its probes to report, then prints a line per
# machine. Exit 0 = every machine reports, 1 = some do not, 2 = no hub.
hub_report() {
    HUB_KEY="$(local_device_key)" "$PY" - "$(hub_local_url)/healthz" <<'PY'
import json, os, sys, time, urllib.request
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
request = urllib.request.Request(sys.argv[1], headers={"Authorization": "Bearer " + os.environ["HUB_KEY"]})  # with PROTECT_STATUS=1 it is asked for
hosts, deadline = None, time.time() + 45
while time.time() < deadline:
    try:
        hosts = json.loads(opener.open(request, timeout=3).read().decode())["hosts"]
        if all(h["up"] for h in hosts.values()):
            break
    except (OSError, ValueError, KeyError):
        pass
    time.sleep(1)
if hosts is None:
    sys.exit(2)
for name, h in hosts.items():
    if h["up"]:
        print("  %s: %d session%s" % (name, h["sessions"], "" if h["sessions"] == 1 else "s"))
    else:
        print("  %s: NOT REPORTING%s" % (name, ": " + h["error"] if h.get("error") else ""))
sys.exit(0 if all(h["up"] for h in hosts.values()) else 1)
PY
}

# The hub's LaunchAgent on macOS, which has no systemd: launchd starts it at login
# and again whenever it stops, as systemd does on Linux. Its output goes to HUB_LOG.
LAUNCH_AGENT=io.github.chrisbeach.agent-control
HUB_LOG="$HOME/Library/Logs/agent-control/hub.log"

# install_launch_agent PLIST: writes the example LaunchAgent there with this checkout's
# paths, and (re)starts it. Exit 1 when launchd will not start it: in the gui domain,
# that of whoever is logged in at the Mac's screen, which an SSH login alone does not have.
install_launch_agent() {
    local plist="$1" domain
    domain="gui/$(id -u)"
    mkdir -p "$(dirname "$plist")" "$(dirname "$HUB_LOG")"
    "$PY" - "$HUB/examples/$LAUNCH_AGENT.plist" "$plist" "$HUB" "$HUB_LOG" <<'PY'
import plistlib, sys
example, plist, hub, log = sys.argv[1:]
with open(example, "rb") as f:
    agent = plistlib.load(f)
agent.update(ProgramArguments=[hub + "/run.sh"], WorkingDirectory=hub, StandardOutPath=log, StandardErrorPath=log)
with open(plist, "wb") as f:
    plistlib.dump(agent, f)
PY
    launchctl bootout "$domain/$LAUNCH_AGENT" 2>/dev/null || true   # one started before, with the old settings
    # bootout returns before launchd has quite let go of the old one, and a bootstrap
    # in that moment fails (5: Input/output error), so it is given a few seconds.
    local tries=0
    until launchctl bootstrap "$domain" "$plist" 2>/dev/null; do
        tries=$((tries + 1))
        [ "$tries" -lt 10 ] || return 1
        sleep 1
    done
}

# hook_tool MACHINE [option]: claude_hook.py there, "." being this machine; its last line, after any warning
# of ssh's, and its exit code. It is piped to the python3 an ssh command finds, as the probe is.
hook_tool() {
    local machine="$1" hook="$HUB/agent_control/claude_hook.py" said status=0
    shift
    if [ "$machine" = . ]; then
        said="$("$PY" "$hook" "$@" 2>&1)" || status=$?
    else
        said="$(ssh -o BatchMode=yes -o ConnectTimeout=8 "$machine" python3 - "$@" < "$hook" 2>&1)" || status=$?
    fi
    printf '%s' "${said##*$'\n'}"
    return "$status"
}

# more PAGE[#HEADING]: where the documentation explains the step (hub/tests/test_docs.py checks that it is there).
more() { ok "More about this: $DOCS/$1"; }

machine_name() { if [ "$1" = . ]; then printf '%s' "$THIS"; else printf '%s' "$1"; fi; }

# What there is now, what is still to do if anything, and what is optional.
finish() {
    local helper="$HOME/.local/bin/agent-control-window" plus
    step "Done"
    if [ -n "$board_name" ] && [ "$do_hub" = 1 ]; then
        ok "Agent Control is set up: the display shows the Claude Code sessions on your machines."
    elif [ -n "$board_name" ]; then
        ok "The display is set up."
    elif [ "$do_hub" = 1 ]; then
        ok "The hub is set up. To add a display, run ./install.sh on this machine."
    else
        ok "The firmware is built, and not yet on a board."
    fi

    if [ "$do_hub" = 1 ]; then
        plus="$(hub_setting AGENT_CONTROL_NEW_SESSION_HOST)"
        if [ -n "$(hub_setting AGENT_CONTROL_FOCUS_COMMAND)" ]; then
            ok "Tap a session on the display to bring its window to the front${plus:+, or + to open a new session on $plus}."
            if [ -x "$helper" ] && ! "$helper" check >/dev/null 2>&1; then
                warn "Before that works here, log out of your desktop and back in once: GNOME loads the new extension only then."
            fi
        else
            ok "Tapping a session will not bring its window to the front yet. If you would like that, your desktop"
            ok "needs a command that does it: $DOCS/hub/README.md#tap-to-raise-a-window"
        fi
    fi
    if [ -n "$board_name" ]; then
        ok "To change the display's Wi-Fi, name or time zone, or turn its picture upside down, open http://$board_name.local/"
    fi
    ok "To update Agent Control later: $DOCS/README.md#updating-and-settings"
    ok "Optional extras, such as status LEDs: $DOCS/README.md#optional-extras"
}

install_hub() {
    step "The hub"
    ok "The hub is a small program that runs on this machine: it collects your Claude Code"
    ok "sessions, and the display shows what it collects."
    more README.md#how-it-works

    step "The hub: Python packages"
    local vpy="$HUB/.venv/bin/python"
    if ! "$vpy" -c "import sys; sys.exit(sys.version_info < (3, 10))" 2>/dev/null || ! venv_pip "$HUB/.venv" --version >/dev/null 2>&1; then
        make_venv "$PY" "$HUB/.venv"
    fi
    venv_pip "$HUB/.venv" install -q --disable-pip-version-check -r "$HUB/requirements.txt" \
        || die "pip could not install the hub's packages (its message is above)."
    ok "In hub/.venv, on $("$vpy" -V 2>&1)"

    step "The hub: settings"
    if [ ! -f "$HUB/.env" ]; then
        cp "$HUB/.env.example" "$HUB/.env"
        ok "Wrote hub/.env from the example"
    else
        ok "Kept your hub/.env"
    fi
    if [ -z "$(local_device_key)" ]; then
        local key_file
        key_file="$(hub_setting AGENT_CONTROL_DEVICE_KEY_FILE)"
        key_file="${key_file:-$KEY_FILE_DEFAULT}"
        mkdir -p "$(dirname "$key_file")"
        ( umask 077; "$PY" -c "import secrets; print(secrets.token_urlsafe(24))" > "$key_file" )
        ok "Wrote a new device key (the secret the display and the hub share) to $key_file"
        more README.md#security
    else
        ok "Kept your device key"
    fi

    local hosts host others=""
    step "The hub: machines to show"
    hosts="$(hub_setting AGENT_CONTROL_HOSTS)"
    if [ -z "$hosts" ]; then
        ok "Their ssh names, separated by commas. This one is $THIS."
        more hub/README.md#configuration
        ask AC_HOSTS "Machines" "$THIS"
        hosts="$(printf '%s' "$AC_HOSTS" | tr -d ' ')"
        case "$hosts" in *[!A-Za-z0-9._,@=-]*) die "A machine name can only have letters, digits, dots, dashes and underscores: $hosts" ;; esac
        # this machine as LABEL=local, so that it is still known as this one when its name changes (a Mac's does, with the network)
        hosts="$(printf '%s' ",$hosts," | sed "s/,$(printf '%s' "$THIS" | sed 's/[.]/[.]/g'),/,$THIS=local,/; s/^,//; s/,$//")"
        hub_set AGENT_CONTROL_HOSTS "$hosts"
        ok "Saved in hub/.env"
    else
        ok "Those in your hub/.env: $hosts"
    fi

    local shown_here=0
    for host in $(printf '%s' "$hosts" | tr ',' ' '); do  # name, or LABEL=target as the hub reads it
        case "$host" in
            *=local|"$THIS") shown_here=1 ;;
            *=*) others="$others ${host#*=}" ;;
            *) others="$others $host" ;;
        esac
    done

    if [ -n "$others" ]; then
        local why
        step "The hub: ssh to the other machines"
        for host in $others; do  # the probe is piped to the python3 an ssh command finds there: nothing is installed
            if ! why="$(ssh -n -o BatchMode=yes -o ConnectTimeout=8 "$host" true 2>&1 >/dev/null)"; then
                warn "$host: \"ssh $host true\" does not work without a prompt, so the display will show it as OFF:"
                warn "  $(printf '%s\n' "$why" | tail -n 1)"
                warn "  Set up key-based login (ssh-copy-id $host) and accept its host key once by hand."
            elif ssh -n -o BatchMode=yes -o ConnectTimeout=8 "$host" 'python3 -c "import sys; sys.exit(sys.version_info < (3, 8))"' 2>/dev/null; then
                ok "$host: ssh works, and so does its python3"
            else
                warn "$host: ssh works, but \"ssh $host python3\" is not Python 3.8 or later, which the hub runs there; the display will show it as OFF."
            fi
        done
    fi

    if [ "$shown_here" = 1 ]; then
        local claude
        # found as the probe finds it: the same list of places (PATH, the native installer, Homebrew, npm, nvm ...)
        claude="$(cd "$HUB" && "$vpy" -c 'from agent_control.probe import find_claude; print(find_claude() or "")' 2>/dev/null || true)"
        if [ -z "$claude" ]; then
            warn "The claude CLI is not on PATH or anywhere Claude Code installs it here: install Claude Code, or this machine shows as OFF."
        elif ! "$vpy" - "$claude" <<'PY'
import json, subprocess, sys
try:
    out = subprocess.run([sys.argv[1], "agents", "--json"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL).stdout
    sys.exit(not isinstance(json.loads(out), list))
except Exception:
    sys.exit(1)
PY
        then
            warn "\"claude agents --json\" does not print a JSON list here: update Claude Code (claude update), or this machine's sessions cannot be read."
        fi
    fi

    if [ "$shown_here" = 0 ] && [ -z "$(cd "$HUB" && "$vpy" -c 'from agent_control.probe import find_claude; print(find_claude() or "")' 2>/dev/null)" ]; then
        ok "There is no claude CLI on this machine, so the rows will not say what is left for you to do:"
        ok "it is the one here that writes those lines. Install Claude Code and log in to have them."
    fi

    step "The hub: Claude Code hook"
    local without="" names="" said status  # the machines that have no hook yet: "." for this one, else an ssh name
    if [ "$shown_here" = 1 ]; then others=". $others"; fi
    for host in $others; do
        status=0
        said="$(hook_tool "$host" --check)" || status=$?
        case "$status" in
            0) ok "$(machine_name "$host"): already there" ;;
            3) without="$without $host"; names="$names${names:+, }$(machine_name "$host")" ;;
            *) warn "$(machine_name "$host"): could not look for it (${said:-no answer})" ;;
        esac
    done
    if [ -n "$without" ]; then
        more hub/README.md#the-claude-code-hook
        if confirm "Install a Claude Code hook on $names, for better summaries of questions?" y; then
            for host in $without; do
                said="$(hook_tool "$host")" && ok "$(machine_name "$host"): installed" \
                    || warn "$(machine_name "$host"): not installed (${said:-no answer})"
            done
        else
            ok "Skipped. To add it later, run ./install.sh hub again."
        fi
    fi

    if [ "$shown_here" = 1 ] && command -v gnome-shell >/dev/null 2>&1 && [ -z "$(hub_setting AGENT_CONTROL_FOCUS_COMMAND)" ]; then
        step "The hub: this machine's GNOME desktop"
        ok "Tap a session on the display to bring its window to the front here, or + to open a new"
        ok "session. This needs a small GNOME extension, installed for you only (no sudo)."
        more desktop/README.md
        if confirm "Install the GNOME extension?" y; then
            "$HERE/desktop/install.sh" >/dev/null || warn "desktop/install.sh failed: run it by hand to see why."
            hub_set AGENT_CONTROL_FOCUS_COMMAND
            [ -n "$(hub_setting AGENT_CONTROL_NEW_SESSION_HOST)" ] || hub_set AGENT_CONTROL_NEW_SESSION_HOST "$THIS"
            [ -n "$(hub_setting AGENT_CONTROL_NEW_SESSION_LAUNCHER)" ] || hub_set AGENT_CONTROL_NEW_SESSION_LAUNCHER agent-control-new
            ok "Installed, and set in hub/.env."
            ok "The + opens the Ptyxis terminal. To use another: $DOCS/desktop/README.md#the--button"
        else
            ok "Skipped. To add it later, run ./install.sh hub again."
        fi
    fi

    step "The hub: running it"
    local service="" follow="" recent="" started=0
    if [ "$OS" = Linux ] && systemctl --user show-environment >/dev/null 2>&1; then
        service="$HOME/.config/systemd/user/agent-control.service"
        follow="journalctl --user -u agent-control -f"
        recent="journalctl --user -u agent-control -n 30"
    elif [ "$OS" = Darwin ]; then
        service="$HOME/Library/LaunchAgents/$LAUNCH_AGENT.plist"
        follow="tail -f $HUB_LOG"
        recent="tail -n 30 $HUB_LOG"
    fi
    if [ -z "$service" ]; then
        ok "No systemd user session here, so it is yours to start and keep running:"
        ok "  $HUB/run.sh"
    elif [ -f "$service" ] || ! fetch "$(hub_local_url)/healthz" "$(local_device_key)" >/dev/null; then
        if [ "$OS" = Darwin ]; then
            if install_launch_agent "$service"; then
                ok "Started as a LaunchAgent, which starts it again at every login (logs: $follow)"
                started=1
            else
                warn "launchd would not start it. Log in at this Mac's screen and run this again, or by hand:"
                warn "  launchctl bootstrap gui/$(id -u) $service"
            fi
        else
            mkdir -p "$(dirname "$service")"
            awk -v run="ExecStart=\"$HUB/run.sh\"" '/^#/ { next } /^ExecStart=/ { print run; next } { print }' \
                "$HUB/examples/agent-control.service" > "$service"
            systemctl --user daemon-reload
            systemctl --user enable -q agent-control
            systemctl --user restart agent-control
            ok "Started as a systemd user service (logs: $follow)"
            if [ "$(loginctl show-user "$(id -un)" -p Linger --value 2>/dev/null)" != yes ]; then
                loginctl enable-linger "$(id -un)" 2>/dev/null \
                    || warn "Could not turn on lingering, so the hub stops when you log out: sudo loginctl enable-linger $(id -un)"
            fi
            started=1
        fi
    else
        ok "A hub you run some other way already answers on port $(hub_port): left as it is."
        ok "Restart it yourself so that it reads the settings above."
        started=1
    fi

    if [ "$started" = 1 ]; then
        local status=0
        hub_report || status=$?
        case "$status" in
            1) warn "Not every machine reports yet (reasons above); $(hub_local_url)/healthz has the latest." ;;
            2) warn "The hub did not answer on $(hub_local_url): $recent" ;;
        esac
    fi

    local port
    port="$(hub_port)"
    if grep -qs '^ENABLED=yes' /etc/ufw/ufw.conf; then
        warn "This machine's firewall (ufw) is on. Let the display in: sudo ufw allow $port/tcp"
    elif [ "$OS" = Linux ] && systemctl is-active -q firewalld 2>/dev/null; then
        warn "This machine's firewall (firewalld) is on. Let the display in:"
        warn "  sudo firewall-cmd --permanent --add-port=$port/tcp && sudo firewall-cmd --reload"
    fi
}

# ---------------------------------------------------------------- the firmware

# A value from firmware/secrets.ini.
fw_setting() {
    "$PY" "$FW/tools/board_settings.py" get "$1"
}

# check_setting WHAT NAME VALUE: stops when VALUE is not one the firmware can be built
# with as its setting NAME (a Wi-Fi password of 5 characters, say). Any character goes.
check_setting() {
    local wrong
    wrong="$(printf '%s' "$3" | "$PY" "$FW/tools/board_settings.py" value "$2" 2>&1)" || die "The $1 will not do: $wrong."
}

# PlatformIO for this firmware, in a directory of its own, so that no other PlatformIO
# on this machine is changed by it or changes it: the core this is tested with, and
# the 2 GB of platform and tools that it downloads. The core is pioarduino's build,
# which the platform would put into this environment itself, over any other.
# firmware/pio runs it.
#
# uv makes the environment, so that its Python is one the platform's packages come
# ready-built for whatever this machine's python3 is: one found here if there is
# one, and one that uv downloads (into the same directory) if not. With a newer
# Python some of those packages would have to be compiled, which takes a C compiler
# and Python's headers; an older one the platform refuses.
install_pio() {
    local venv="$PIO_HOME/penv" start="$PIO_HOME/uv"
    if "$venv/bin/python" -c "
import importlib.metadata as m, sys
sys.exit(m.version('pioarduino') != '$PIO_CORE_VERSION')" 2>/dev/null; then
        ok "PlatformIO core $PIO_CORE_VERSION is in $PIO_HOME"
        return
    fi
    mkdir -p "$PIO_HOME"
    make_venv "$PY" "$start"
    venv_pip "$start" install -q --disable-pip-version-check uv || die "pip could not install uv (its message is above)."
    rm -rf "$venv"
    # uv goes into the new environment too: the platform installs its own packages with it.
    ( export UV_PYTHON_INSTALL_DIR="$PIO_HOME/python" UV_CACHE_DIR="$PIO_HOME/.cache/uv" PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
      "$start/bin/uv" venv -q --python "$PIO_PYTHONS" "$venv" \
          && "$start/bin/uv" pip install -q --python "$venv/bin/python" "pioarduino==$PIO_CORE_VERSION" uv
    ) || die "uv could not set up PlatformIO (its message is above). It downloads a Python when this machine has
none of the versions the ESP32 platform's packages are built for ($PIO_PYTHONS), and PlatformIO from PyPI."
    rm -rf "$start"
    ok "Installed PlatformIO core $PIO_CORE_VERSION in $PIO_HOME, on $("$venv/bin/python" -V 2>&1) (apart from any other PlatformIO here)"
}

# The serial port of a board plugged in here; empty when there is none.
find_board() {
    if [ -n "${AC_UPLOAD_PORT:-}" ]; then
        printf '%s' "$AC_UPLOAD_PORT"
        return
    fi
    usb_ports "$BOARD_USB_ID" | head -n 1
}

# usb_ports VID:PID: the serial ports of that kind here, a line each.
usb_ports() {
    "$PIO" device list --json-output 2>/dev/null | "$PY" -c "
import json, sys
try:
    ports = [p['port'] for p in json.load(sys.stdin) if 'VID:PID=$1' in p.get('hwid', '').upper()]
except ValueError:
    ports = []
print('\n'.join(ports))"
}

# Lets this user open the board's serial port: PlatformIO's udev rules, which need sudo.
allow_serial() {
    local port="$1" rules
    rules="$("$PIO_HOME/penv/bin/python" -c "
import os, platformio
print(os.path.join(os.path.dirname(platformio.__file__), 'assets', 'system', '99-platformio-udev.rules'))" 2>/dev/null || true)"
    if [ -f "$rules" ] && [ "$INTERACTIVE" = 1 ] && command -v sudo >/dev/null 2>&1 \
        && confirm "You cannot write to $port. Install PlatformIO's udev rules, which let you? (needs sudo)" y; then
        sudo install -m 644 "$rules" /etc/udev/rules.d/99-platformio-udev.rules
        sudo udevadm control --reload-rules
        sudo udevadm trigger
        sleep 2
    fi
    [ -w "$port" ] || die "You cannot write to $port. Either add yourself to the group that owns it and log in again:
  sudo usermod -aG $(stat -c %G "$port" 2>/dev/null || echo dialout) $(id -un)
or install PlatformIO's udev rules (https://docs.platformio.org/en/latest/core/installation/udev-rules.html)
and plug the board in again. Then: ./install.sh firmware"
}

write_secrets() {
    local key
    if [ -n "${AC_WIFI_SSID:-}" ]; then  # else it is chosen on the board's screen
        ask_setting AC_WIFI_SSID wifi_ssid "Wi-Fi network name"
        ask_setting AC_WIFI_PASSWORD wifi_password "Wi-Fi password (not shown)" "" secret
    fi

    key="$(local_device_key)"
    if [ -n "$key" ]; then
        if [ -z "${AC_HUB_URL:-}" ]; then
            AC_HUB_URL="$(hub_address)"
            ok "The display will use the hub on this machine, at $AC_HUB_URL"
            [ -n "$(mdns_name)" ] || warn "Reserve that IP address for this machine in your router's settings: the display looks for the hub there."
        fi
    elif [ -z "${AC_HUB_URL:-}" ] || [ -z "${AC_DEVICE_KEY:-}" ]; then
        ok "The display gets your sessions from the hub, a program on a machine that is always on."
        ok "This machine has none. If no other has either, stop here (Ctrl-C) and run ./install.sh hub"
        ok "on the one it should run on. If one has, two things from it are needed:"
        ok "  its address: http://, its name or IP address, then :8767, such as http://my-server.local:8767"
        ok "  its device key: what this prints there: cat ~/.config/agent-control/device_key"
    fi
    ask AC_HUB_URL "The hub's address"
    case "$AC_HUB_URL" in http://*|https://*) ;; *) AC_HUB_URL="http://$AC_HUB_URL" ;; esac
    case "$AC_HUB_URL" in https://*|http://*:[0-9]*) ;; *) AC_HUB_URL="${AC_HUB_URL%/}:8767" ;; esac
    AC_HUB_URL="${AC_HUB_URL%/}"
    if [ -n "$key" ]; then AC_DEVICE_KEY="${AC_DEVICE_KEY:-$key}"; fi   # this machine's own: not asked for, nor shown
    ask_setting AC_DEVICE_KEY device_key "The hub's device key"
    check_setting "hub address" hub_url "$AC_HUB_URL"

    local status=0
    fetch "$AC_HUB_URL/api/fleet" "$AC_DEVICE_KEY" >/dev/null || status=$?
    case "$status" in
        0) ok "The hub at $AC_HUB_URL answers, and accepts the key" ;;
        4) die "The hub at $AC_HUB_URL refuses that device key: it must be the contents of $KEY_FILE_DEFAULT on the hub's machine." ;;
        *) warn "No answer from a hub at $AC_HUB_URL from here. If the address is right (and the hub is running,"
           warn "with port ${AC_HUB_URL##*:} open in its firewall), carry on; the board will say NO LINK TO THE HUB if not."
           confirm "Carry on with that address?" y || die "Run this again when the hub answers." ;;
    esac

    AC_HOSTNAME="${AC_HOSTNAME:-agent-display}"
    AC_TIMEZONE="${AC_TIMEZONE:-auto}"  # the hub's
    check_setting "AC_HOSTNAME setting" hostname "$AC_HOSTNAME"
    check_setting "AC_TIMEZONE setting" timezone "$AC_TIMEZONE"
    AC_ROTATE_180="${AC_ROTATE_180:-0}"
    check_setting "AC_ROTATE_180 setting" rotate_180 "$AC_ROTATE_180"

    ( umask 077
      "$PY" - "$FW/secrets.ini.example" "$FW/secrets.ini" \
          wifi_ssid "${AC_WIFI_SSID:-}" wifi_password "${AC_WIFI_PASSWORD:-}" hub_url "$AC_HUB_URL" device_key "$AC_DEVICE_KEY" \
          hostname "$AC_HOSTNAME" timezone "$AC_TIMEZONE" rotate_180 "$AC_ROTATE_180" <<'PY'
import os, re, sys
example, path = sys.argv[1:3]
values = dict(zip(sys.argv[3::2], (os.fsencode(v).decode("utf-8") for v in sys.argv[4::2])))  # UTF-8 whatever the locale
lines = []
for line in open(example, encoding="utf-8").read().splitlines():
    name = re.match(r"(\w+)\s*=", line)
    lines.append("%s = %s" % (name.group(1), values[name.group(1)]) if name and name.group(1) in values else line)
open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
PY
    )
    ok "Wrote firmware/secrets.ini (the display's name, time zone and status LEDs are in there to edit)"
}

install_firmware() {
    step "The firmware: PlatformIO"
    command -v git >/dev/null 2>&1 || die "The ESP32 platform PlatformIO builds with needs git: $(package_hint git), then run this again."
    install_pio

    step "The firmware: settings"
    more firmware/README.md#settings-and-setup-mode
    if [ -f "$FW/secrets.ini" ]; then
        "$PY" "$FW/tools/board_settings.py" check || die "That is your firmware/secrets.ini as it stands: put it right (secrets.ini.example
says what each line is), or move it away to be asked for everything again."
        ok "Kept your firmware/secrets.ini"
    else
        write_secrets
    fi

    step "The firmware: building"
    if [ ! -d "$PIO_HOME/packages/framework-espidf" ]; then
        ok "This first build downloads ESP-IDF, its compilers and LVGL (about 2 GB, into"
        ok "$PIO_HOME) and takes several minutes."
    fi
    ( cd "$FW" && "$PIO" run ) || die "The build failed (its messages are above). More on the build: $DOCS/firmware/README.md#build-and-flash"

    if [ "$FLASH" = 0 ]; then
        ok "Built: firmware/.pio/build/waveshare7/firmware.bin. To flash it, plug the board in and"
        ok "run ./install.sh firmware"
        return
    fi

    step "The firmware: flashing the board over USB"
    local port name again=0
    port="$(find_board)"
    while [ -z "$port" ]; do
        if [ "$INTERACTIVE" = 0 ]; then
            die "The firmware is built, but no board is plugged in here (an Espressif USB JTAG/serial device, $BOARD_USB_ID).
Connect its socket marked USB (not UART1) with a USB-C data cable and run: ./install.sh firmware"
        fi
        warn "No board found (an Espressif USB JTAG/serial device, $BOARD_USB_ID, in lsusb)."
        if [ -n "$(usb_ports "$BOARD_UART_ID")" ]; then
            warn "There is a USB serial adapter ($BOARD_UART_ID), which is what the board's other socket, UART1, shows as:"
            warn "move the cable to the socket marked USB."
        elif [ "$again" = 1 ]; then
            warn "Try another cable: many only charge. Still nothing? Hold the board's BOOT button while you plug it in, then let go."
            more README.md#troubleshooting
        fi
        again=1
        if grep -qis microsoft /proc/version; then
            warn "Under WSL, attach it to Linux first: usbipd attach --wsl --busid <its bus id>, from Windows."
        fi
        read -r -p "  Connect its socket marked USB (not UART1) to this computer with a USB-C data cable, then press Enter (Ctrl-C to stop): " _
        port="$(find_board)"
    done
    if [ -z "${AC_UPLOAD_PORT:-}" ] && [ "$(usb_ports "$BOARD_USB_ID" | wc -l)" -gt 1 ]; then  # every ESP32-S3, C3 and C6 has this ID
        warn "More than one ESP32 is plugged in here, and they cannot be told apart: $(usb_ports "$BOARD_USB_ID" | tr '\n' ' ')"
        [ "$INTERACTIVE" = 1 ] || die "Unplug the others, or say which in AC_UPLOAD_PORT. Then run: ./install.sh firmware"
        ask AC_UPLOAD_PORT "The port of the one to flash (what is on it is replaced)"
        port="$AC_UPLOAD_PORT"
    fi
    ok "The board is on $port"
    if [ "$OS" = Linux ] && [ ! -w "$port" ]; then allow_serial "$port"; fi
    ( cd "$FW" && "$PIO" run -t upload --upload-port "$port" ) || die "The upload failed (its messages are above)."

    name="$(fw_setting hostname)"
    step "The firmware: first start"
    ok "Unplug the board and plug it back in: after a USB flash the chip can stay in its"
    ok "download mode (backlight on, screen black)."
    if [ -z "$(fw_setting wifi_ssid)" ]; then
        ok "If it lists Wi-Fi networks, choose yours on its screen: 2.4 GHz, with a WPA2 or WPA3 password."
    fi
    if [ "$INTERACTIVE" = 1 ]; then
        read -r -p "  Press Enter once the device has joined your Wi-Fi network and your Claude sessions are displayed: " _
        local tries=0 status=""
        while [ "$tries" -lt 20 ] && ! status="$(fetch "http://$name.local/status")"; do
            tries=$((tries + 1))
            sleep 3
        done
        if [ -n "$status" ]; then
            ok "The display is on your network, at http://$name.local/"
        else
            warn "http://$name.local/status does not answer from here. If the screen shows your sessions, .local"
            warn "names just do not resolve on this network; if not: $DOCS/README.md#troubleshooting"
        fi
    fi
    board_name="$name"
}

# ---------------------------------------------------------------- the display and this hub

# A display already on this network (flashed from the browser, say) is given this hub's address and
# key, so that nobody has to type them. Exit 0 = there is one, and nothing to flash; 1 = there is none,
# or it would not take them.
connect_display() {
    local name="${AC_HOSTNAME:-agent-display}" url key hub now="" uses="" said tries=0
    url="http://$name.local"
    case "$(fetch "$url/status")" in *'"project":"agent-display"'*) ;; *) return 1 ;; esac
    step "The display"
    key="$(local_device_key)"
    hub="$(hub_address)"
    if now="$(fetch "$url/settings" "$key")"; then  # it has this hub's key
        uses="$(printf '%s' "$now" | "$PY" -c 'import json, sys; print(json.load(sys.stdin).get("hub_url", ""))')"
    fi
    if [ "$uses" = "$hub" ]; then
        ok "$name is connected to this hub"
        board_name="$name"
        return 0
    elif [ -n "$uses" ]; then
        confirm "$name uses the hub at $uses. Move it to this one?" n || return 0
    else
        confirm "Found $name on your network. Connect it to this hub?" y || return 0
    fi
    if ! said="$(DEVICE_KEY="$key" "$PY" "$FW/tools/board_settings.py" push --host "$name.local" --restart \
            "hub_url=$hub" "device_key=$key" 2>&1)"; then
        warn "$said"
        warn "If it has another hub's key, change it on its page, $url/"
        return 1
    fi
    board_name="$name"
    sleep 3  # it answers, then restarts
    while ! fetch "$url/settings" "$key" >/dev/null; do
        tries=$((tries + 1))
        if [ "$tries" -ge 15 ]; then
            warn "It took the settings, but has not come back yet. Its screen says what it is waiting for."
            return 0
        fi
        sleep 2
    done
    ok "Connected: it shows your sessions in a few seconds"
}

# ---------------------------------------------------------------- main

[ "$(id -u)" != 0 ] || die "Run this as yourself, not as root: the hub reads your own Claude Code sessions."
case "$OS" in Linux|Darwin) ;; *) die "This script is for Linux and macOS; on $OS, follow the manual steps in hub/README.md and firmware/README.md." ;; esac
PIO="$FW/pio"

do_hub=0
do_firmware=0
board_name=""  # the display's, once one is set up
case "$part" in
    hub) do_hub=1 ;;
    firmware) do_firmware=1 ;;
    all)
        do_hub=1
        if [ "$OS" = Darwin ]; then
            step "Agent Control"
            ok "The hub belongs on a machine that is always on. On a Mac it runs as a LaunchAgent,"
            ok "so only while you are logged in there. The firmware can be flashed from here."
            confirm "Set up the hub on this Mac all the same?" n || do_hub=0
        fi
        do_firmware=1 ;;
esac

# The hub runs on this Python, so it must be 3.10 or later. The firmware half only starts
# from it (install_pio gets PlatformIO a Python of its own), so there an older one will do.
if [ "$do_hub" = 1 ]; then
    PY="$(find_python 10)" || die "The hub needs Python 3.10 or later, and there is none on PATH, in /opt/homebrew/bin or in /usr/local/bin.
Get one ($(package_hint)), then run this again."
else
    PY="$(find_python 8)" || die "This needs a python3 to start from (3.8 or later), and there is none on PATH, in /opt/homebrew/bin
or in /usr/local/bin. Get one ($(package_hint)), then run this again."
fi

if [ "$do_hub" = 1 ]; then install_hub; fi
if [ "$part" = all ] && [ "$do_hub" = 1 ]; then
    if [ "$FLASH" = 1 ] && connect_display; then
        do_firmware=0
    else
        step "The firmware"
        if ! confirm "Build it here and flash the board over USB? (downloads about 2 GB of tools)" y; then
            do_firmware=0
            ok "Then flash it from your browser: https://chrisbeach.github.io/claude-agent-control/flash/"
            ok "Choose your Wi-Fi on its screen, and run this again to connect it to this hub."
        fi
    fi
fi
if [ "$do_firmware" = 1 ]; then install_firmware; fi

finish

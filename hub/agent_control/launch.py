#!/usr/bin/env python3
"""Opens a new Claude Code session on this computer's desktop, as a click on its launcher would.

    python3 launch.py <desktop id>        e.g. claude-terminal (for claude-terminal.desktop)

The launcher is a .desktop entry whose command opens a terminal running `claude`.
The caller here is outside the desktop session (the hub, usually over SSH), so that
command is started as a transient service of the user's systemd manager, not as a
child: it gets the desktop session's environment (the display, the session bus) and
none of the caller's (SSH_CONNECTION and the rest), and it outlives the connection.

A desktop counts as there when systemd's graphical-session.target is active (GNOME,
KDE Plasma, uwsm) or, for desktops that never start that target (XFCE, i3, sway or
Hyprland run by hand), when a display can be found: in the user manager's own
environment, where those desktops' setup scripts often import it, or else in a
running process of the user's. A display found in a process is passed on to the
terminal, as the manager does not have it.

Exit 0 once the terminal is running; otherwise 1 with one line on stderr,
`agent-control: <why>`, which the hub passes on to the display.

Standard library only, in one file: the hub runs it directly on its own host and
pipes it to `python3 -` over SSH on another, so nothing has to be installed there.
"""
import os
import re
import secrets
import shlex
import socket
import subprocess
import sys
import time

PREFIX = "agent-control: "
DESKTOP_ID = re.compile(r"\A[A-Za-z0-9._-]+\Z")
FIELD_CODE = re.compile(r"\A%[A-Za-z]\Z")  # %u, %F ...: where a launcher would put files; there are none
X_DISPLAY = re.compile(r"\A(?:unix)?:(\d+)(?:\.\d+)?\Z")  # a local X server; host:N is one reached over the network
# What a window needs from the desktop session it opens in, copied from a process when the manager lacks it.
SESSION_VARIABLES = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_CURRENT_DESKTOP",
                     "XDG_SESSION_TYPE")
COMMAND_TIMEOUT_SECONDS = 5
SETTLE_SECONDS = 1.0  # a terminal that cannot open its window is gone again well within this


class Failure(Exception):
    """Something the person at the display should be told."""


def desktop_file(desktop_id):
    """The entry's path, searched as the desktop itself does: the user's own directory first."""
    data_home = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    data_dirs = (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    for directory in [data_home, *data_dirs]:
        path = os.path.join(directory, "applications", desktop_id + ".desktop")
        if os.path.isfile(path):
            return path
    return None


def command_of(path):
    """The entry's Exec line as an argument list, without its field codes; None when it has none."""
    section = ""
    with open(path, encoding="utf-8", errors="replace") as entry:
        for line in entry:
            line = line.strip()
            if line.startswith("["):
                section = line
            elif section == "[Desktop Entry]" and line.startswith("Exec="):
                argv = [arg.replace("%%", "%") for arg in shlex.split(line[len("Exec="):]) if not FIELD_CODE.match(arg)]
                return argv or None
    return None


def systemd(*argv):
    """One call to the user's systemd manager; None when it cannot be made at all."""
    env = dict(os.environ)
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")  # where the manager listens; unset under cron or env -i
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=COMMAND_TIMEOUT_SECONDS, env=env,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None


def host_name():
    return socket.gethostname().split(".")[0]


def under(root, path):
    """`path` inside `root`, which is / except in the tests."""
    return os.path.join(root, path.lstrip("/"))


def has_display(environment, root):
    """Whether these variables name a display that is there: a Wayland compositor's socket in the runtime
    directory, or a local X server's socket. A display that was (an old session's, an SSH login's) is not one."""
    runtime = environment.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    wayland = environment.get("WAYLAND_DISPLAY")
    if wayland and os.path.exists(under(root, os.path.join(runtime, wayland))):
        return True
    x = X_DISPLAY.match(environment.get("DISPLAY", ""))
    return bool(x) and os.path.exists(under(root, f"/tmp/.X11-unix/X{x.group(1)}"))


def display_of_a_process(root):
    """The session variables of the first of the user's own processes that has a display; None when none has.
    A process's environment is where a desktop that tells systemd nothing still keeps its display (Linux's /proc)."""
    proc = under(root, "/proc")
    try:
        pids = sorted((name for name in os.listdir(proc) if name.isdigit()), key=int)
    except OSError:
        return None
    for pid in pids:
        try:
            if os.stat(os.path.join(proc, pid)).st_uid != os.getuid():
                continue
            with open(os.path.join(proc, pid, "environ"), "rb") as environ:
                entries = environ.read().decode("utf-8", "replace").split("\0")
        except OSError:  # gone since the listing, or not ours to read
            continue
        environment = dict(entry.split("=", 1) for entry in entries if "=" in entry)
        if has_display(environment, root):
            return {name: environment[name] for name in SESSION_VARIABLES if environment.get(name)}
    return None


def desktop_environment(root="/"):
    """What the terminal's unit needs to open on the user's desktop, beyond the manager's own environment:
    {} when the manager has the desktop already, the session's variables when they came from a process.
    None when there is no desktop to open on."""
    manager = systemd("systemctl", "--user", "show-environment")
    if manager is None or manager.returncode != 0:
        raise Failure(f"There is no systemd user manager on {host_name()} to start the terminal in")
    session = systemd("systemctl", "--user", "is-active", "graphical-session.target")
    if session is not None and session.stdout.strip() == "active":
        return {}
    # show-environment quotes a value only when it has to, which a display's name never does
    environment = dict(line.split("=", 1) for line in manager.stdout.splitlines() if "=" in line)
    if has_display(environment, root):
        return {}
    return display_of_a_process(root)


def launch(desktop_id, root="/"):
    """Starts the entry's command in the desktop session; returns the transient unit's name."""
    host = host_name()
    if not DESKTOP_ID.match(desktop_id):
        raise Failure("That is not a launcher's name")
    path = desktop_file(desktop_id)
    argv = command_of(path) if path else None
    if not argv:
        raise Failure(f"There is no Claude launcher on {host}")
    environment = desktop_environment(root)
    if environment is None:
        raise Failure(f"Nobody is logged in at {host}'s desktop")
    unit = f"claude-terminal-{secrets.token_hex(4)}.service"
    # Type=exec: systemd-run fails if the command cannot be executed. KillMode=process: closing the
    # terminal ends the terminal alone, as it does for one opened from the desktop.
    started = systemd("systemd-run", "--user", "--collect", "--quiet", "--unit", unit,
                      "--description", f"Claude Code terminal ({desktop_id}), opened from the agent-control display",
                      "-p", "Type=exec", "-p", "KillMode=process",
                      *(f"--setenv={name}={value}" for name, value in environment.items()), "--", *argv)
    if started is None or started.returncode != 0:
        why = (started.stderr.strip().splitlines() or [""])[-1] if started else ""
        raise Failure(f"The terminal could not be started on {host}" + (f" — {why}" if why else ""))
    time.sleep(SETTLE_SECONDS)
    state = systemd("systemctl", "--user", "is-active", unit)
    if state is None or state.stdout.strip() != "active":
        raise Failure(f"The terminal did not stay open on {host}")
    return unit


def main(argv=None, root="/"):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(f"{PREFIX}usage: launch.py <desktop id>", file=sys.stderr)
        return 2
    try:
        print(launch(args[0], root))
    except Failure as failure:
        print(f"{PREFIX}{failure}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

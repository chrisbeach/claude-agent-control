"""launch.py against stand-in `systemctl` and `systemd-run`: what it starts, and what it says when it cannot."""
import os
import subprocess
import sys

from agent_control import hub as hub_module
from agent_control import launch as launch_module

LAUNCHER = "claude-terminal"
ENTRY = """[Desktop Entry]
Type=Application
Name=Claude
Exec=ptyxis -s --gapplication-app-id=claude-terminal --title="Claude Code" -- /home/alice/bin/claude-terminal.sh %U
[Desktop Action other]
Exec=not-this-one
"""
# systemctl: `show-environment` prints $MANAGER_ENV (or fails, with no manager, when $NO_MANAGER is set),
# `is-active graphical-session.target` answers $SESSION, `is-active <unit>` answers $UNIT_STATE.
SYSTEMCTL = """#!/bin/sh
[ "$1" = "--user" ] || exit 3
[ -n "$XDG_RUNTIME_DIR" ] || exit 4
if [ "$2" = show-environment ]; then
    [ -z "$NO_MANAGER" ] || { echo "Failed to connect to bus: No medium found" >&2; exit 1; }
    printf '%s\\n' "$MANAGER_ENV"; exit 0
fi
[ "$2" = is-active ] || exit 3
case "$3" in graphical-session.target) echo "$SESSION";; *) echo "$UNIT_STATE";; esac
"""
# systemd-run: records its arguments one per line, or fails as the real one does.
SYSTEMD_RUN = """#!/bin/sh
[ -z "$RUN_FAILS" ] || { echo "Failed to start transient service unit: $RUN_FAILS" >&2; exit 1; }
printf '%s\\n' "$@" > "$RECORD"
"""


def stand_ins(tmp_path, entry=ENTRY, **env):
    """The launcher and the stand-in commands under tmp_path; the environment to run launch.py in."""
    apps, bin_dir = tmp_path / "share" / "applications", tmp_path / "bin"
    apps.mkdir(parents=True, exist_ok=True)
    bin_dir.mkdir(exist_ok=True)
    if entry:
        (apps / f"{LAUNCHER}.desktop").write_text(entry)
    for name, script in (("systemctl", SYSTEMCTL), ("systemd-run", SYSTEMD_RUN)):
        (bin_dir / name).write_text(script)
        (bin_dir / name).chmod(0o755)
    return {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path), "XDG_DATA_HOME": str(tmp_path / "share"),
            "XDG_DATA_DIRS": str(tmp_path / "nowhere"), "RECORD": str(tmp_path / "ran"), "SESSION": "active", "UNIT_STATE": "active",
            "MANAGER_ENV": "XDG_RUNTIME_DIR=/run/user/1000", **env}


def launch(tmp_path, launcher=LAUNCHER, entry=ENTRY, **env):
    settings = stand_ins(tmp_path, entry, **env)
    # as the hub runs it: the script on stdin. No XDG_RUNTIME_DIR, as under a bare environment.
    with hub_module.LAUNCH_PATH.open("rb") as script:
        return subprocess.run([sys.executable, "-", launcher], stdin=script, capture_output=True, text=True, env=settings)


def launch_on(tmp_path, monkeypatch, capsys, files, uid=None, **env):
    """launch.py in this process, on a desktop that has not started graphical-session.target, with `files`
    ({path: content}) standing in for /proc, the runtime directory and /tmp/.X11-unix. Returns what run() does."""
    root = tmp_path / "root"
    for path, content in files.items():
        (root / path.lstrip("/")).parent.mkdir(parents=True, exist_ok=True)
        (root / path.lstrip("/")).write_bytes(content.encode())
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    for name, value in stand_ins(tmp_path, SESSION="inactive", **env).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(launch_module, "SETTLE_SECONDS", 0)
    if uid is not None:
        monkeypatch.setattr(launch_module.os, "getuid", lambda: uid)
    status = launch_module.main([LAUNCHER], root=str(root))
    out, err = capsys.readouterr()
    return subprocess.CompletedProcess([], status, out, err)


def ran(tmp_path):
    record = tmp_path / "ran"
    return record.read_text().splitlines() if record.exists() else None


def setenv_of(arguments):
    return [arg for arg in arguments if arg.startswith("--setenv")]


def test_it_starts_the_launchers_command_as_a_user_service(tmp_path):
    done = launch(tmp_path)
    assert done.returncode == 0 and done.stderr == ""
    ran = (tmp_path / "ran").read_text().splitlines()
    unit = done.stdout.strip()
    assert unit.startswith("claude-terminal-") and unit.endswith(".service") and unit in ran
    assert ran[:2] == ["--user", "--collect"] and "Type=exec" in ran and "KillMode=process" in ran
    # the Exec line, quoting honoured and the %U field code dropped; a later section's Exec is not the launcher's
    assert ran[ran.index("--") + 1:] == ["ptyxis", "-s", "--gapplication-app-id=claude-terminal", "--title=Claude Code", "--",
                                         "/home/alice/bin/claude-terminal.sh"]


def test_it_says_why_in_one_line_when_it_cannot(tmp_path):
    host = os.uname().nodename.split(".")[0]
    cases = [
        (dict(entry=""), f"There is no Claude launcher on {host}"),
        (dict(entry="[Desktop Entry]\nName=No command\n"), f"There is no Claude launcher on {host}"),
        (dict(launcher="../../etc/passwd"), "That is not a launcher's name"),
        (dict(NO_MANAGER="1"), f"There is no systemd user manager on {host} to start the terminal in"),
        (dict(RUN_FAILS="Unit name is not valid."), f"The terminal could not be started on {host} — Failed to start transient service unit: Unit name is not valid."),
        (dict(UNIT_STATE="inactive"), f"The terminal did not stay open on {host}"),
    ]
    for number, (settings, said) in enumerate(cases):
        done = launch(tmp_path / str(number), **settings)
        assert (done.returncode, done.stdout, done.stderr) == (1, "", f"agent-control: {said}\n"), settings
        if "NO_MANAGER" in settings or "entry" in settings or "launcher" in settings:
            assert not (tmp_path / str(number) / "ran").exists()  # nothing was started


def test_a_desktop_without_graphical_session_target_is_found_by_its_display(tmp_path, monkeypatch, capsys):
    uid = os.getuid()
    # the manager has the display (an i3 config's `dbus-update-activation-environment --systemd DISPLAY`)
    for number, (manager, socket) in enumerate([
        (f"DISPLAY=:1\nXDG_RUNTIME_DIR=/run/user/{uid}", "/tmp/.X11-unix/X1"),
        (f"WAYLAND_DISPLAY=wayland-1\nXDG_RUNTIME_DIR=/run/user/{uid}", f"/run/user/{uid}/wayland-1"),
    ]):
        where = tmp_path / str(number)
        done = launch_on(where, monkeypatch, capsys, {socket: ""}, MANAGER_ENV=manager)
        assert (done.returncode, done.stderr) == (0, ""), manager
        assert ran(where) and setenv_of(ran(where)) == []  # the manager passes on its own environment


def test_a_display_found_in_a_process_is_passed_to_the_terminal(tmp_path, monkeypatch, capsys):
    session = {"DISPLAY": ":0", "XAUTHORITY": "/home/alice/.Xauthority", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
               "XDG_CURRENT_DESKTOP": "XFCE", "XDG_SESSION_TYPE": "x11"}
    files = {
        "/proc/17/environ": "DISPLAY=localhost:10.0\0SSH_CONNECTION=10.0.0.2 50000 10.0.0.1 22\0",  # an SSH login's forwarded X: not here
        "/proc/18/environ": "WAYLAND_DISPLAY=wayland-5\0",  # a compositor that has gone
        "/proc/4242/environ": "\0".join(f"{name}={value}" for name, value in {**session, "SHELL": "/bin/bash"}.items()) + "\0",
        "/proc/self": "",
        "/tmp/.X11-unix/X0": "",
    }
    done = launch_on(tmp_path, monkeypatch, capsys, files, MANAGER_ENV="WAYLAND_DISPLAY=wayland-0")  # the manager's display is stale
    assert (done.returncode, done.stderr) == (0, "")
    arguments = ran(tmp_path)
    assert setenv_of(arguments) == [f"--setenv={name}={value}" for name, value in session.items()]
    assert arguments.index("--") > arguments.index(setenv_of(arguments)[-1])  # options, then the command


def test_nobody_is_logged_in_without_a_display_of_the_users_own(tmp_path, monkeypatch, capsys):
    host = os.uname().nodename.split(".")[0]
    files = {"/proc/4242/environ": "DISPLAY=:0\0", "/tmp/.X11-unix/X0": ""}
    for number, (uid, which) in enumerate([(None, {}), (os.getuid() + 1, files)]):  # no process at all; only someone else's
        where = tmp_path / str(number)
        done = launch_on(where, monkeypatch, capsys, which, uid=uid)
        assert (done.returncode, done.stdout, done.stderr) == (1, "", f"agent-control: Nobody is logged in at {host}'s desktop\n")
        assert ran(where) is None

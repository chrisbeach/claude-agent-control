"""Running a command on a host: here when it is the hub's own, over SSH otherwise.

A host's probe connection doubles as its SSH master (ControlMaster), so a tap's focus or launch command goes down
it instead of opening a connection of its own: no handshake, about 0.2 s sooner on the desk. No ControlPersist: the
master is the probe's own ssh and goes when it does; while a probe is down, a command connects on its own.
"""
import asyncio
import contextlib
import logging
import os
import pathlib
import signal

from . import fleet

log = logging.getLogger("agent_control")

SSH_OPTIONS = ("-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2")
CONTROL_DIR = "~/.cache/agent-control/ssh"
UNIX_SOCKET_PATH_MAX = 103   # sun_path is 104 bytes on macOS (108 on Linux), with the NUL; ssh refuses a longer ControlPath
CONTROL_NAME_CHARS = 40      # ssh's %C: a SHA-1, in hex
# A focus or launch command that fails may explain why in one stderr line starting with this; the display prints it.
MESSAGE_PREFIX = "agent-control: "
COMMAND_TIMEOUT_SECONDS = 10   # a switch or a launch that has not answered by now is given up on
MESSAGE_CHARS = 96             # the firmware's buffer for the line it shows


def control_path(directory):
    """Where the hub's SSH masters listen, "<directory>/%C"; "" (every command connects on its own) when there is no
    directory, or a socket in it would be too long for ssh, which would then refuse to connect at all."""
    if not directory:
        return ""
    path = pathlib.Path(directory).expanduser()
    if len(str(path)) + 1 + CONTROL_NAME_CHARS > UNIX_SOCKET_PATH_MAX:
        log.warning("%s is too long a path for SSH control sockets; every command connects on its own", path)
        return ""
    return str(path / "%C")


class Remote:
    def __init__(self, control_dir=CONTROL_DIR):
        self.control_path = control_path(control_dir)

    def ssh(self, target, command, master=False):
        """The ssh command line that runs `command` on another host. The probe's (`master`) becomes the host's SSH
        master when none is listening; the others go down the master when one is, and connect on their own when not."""
        options = list(SSH_OPTIONS)
        if self.control_path:
            pathlib.Path(self.control_path).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            options += ["-o", f"ControlPath={self.control_path}", "-o", f"ControlMaster={'auto' if master else 'no'}"]
        return ["ssh", *options, target, command]

    async def run(self, target, command, stdin=asyncio.subprocess.DEVNULL):
        """Runs a shell command on a host (`target`: fleet.LOCAL or an ssh destination). Returns (exit status,
        stderr); (None, "") when it has not finished within COMMAND_TIMEOUT_SECONDS."""
        argv = ["sh", "-c", command] if target == fleet.LOCAL else self.ssh(target, command)
        proc = await asyncio.create_subprocess_exec(*argv, stdin=stdin, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
                                                    start_new_session=True)  # its own group: a timeout kills all of it
        try:
            _, err = await asyncio.wait_for(proc.communicate(), COMMAND_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)  # children too: one left holding stderr would keep the pipe open
            await proc.wait()  # reaped: no zombie, and the transport closes while the loop still runs
            return None, ""
        return proc.returncode, err.decode(errors="replace")


def refusal(label, target, status, err, otherwise):
    """Why a command on a host did not do its job, as a line for the display: the command's own words for
    the person at the desk ("<MESSAGE_PREFIX><summary> — <more>" on stderr) when it left any, else `otherwise`."""
    where = fleet.display_text(label, fleet.HOST_CHARS)
    if status is None:
        return f"NO ANSWER FROM {where}"
    if status == 255 and target != fleet.LOCAL:
        return f"CANNOT REACH {where}"
    said = [line[len(MESSAGE_PREFIX):] for line in err.splitlines() if line.startswith(MESSAGE_PREFIX)]
    return (fleet.display_text(said[-1].split(" — ")[0], MESSAGE_CHARS) if said else "") or otherwise

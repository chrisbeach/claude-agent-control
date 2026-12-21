"""The hub's settings: every AGENT_CONTROL_* environment variable, read and checked in one place.

A bad value stops the hub at startup with a line saying which setting and why, rather than surfacing later as
a display that quietly shows less. A variable that looks like a setting but is not one (a typo, usually) is
named in a warning, with the setting it most resembles.
"""
import difflib
import logging
import math
import os
import pathlib
import re
import socket
from dataclasses import dataclass, field

from . import fleet
from .probe import find_claude
from .remote import CONTROL_DIR

log = logging.getLogger("agent_control")

PREFIX = "AGENT_CONTROL_"
SETTINGS = ("HOSTS", "DEVICE_KEY", "DEVICE_KEY_FILE", "PORT", "BIND", "INTERVAL", "NEW_SESSION_HOST",
            "NEW_SESSION_LAUNCHER", "FOCUS_COMMAND", "CLAUDE", "PROMETHEUS", "USAGE_WINDOWS", "PROTECT_STATUS",
            "TIMEZONE")
# Read by other parts of the repository (install.sh, the firmware's build), not by the hub; no warning for these.
ELSEWHERE = ("PLATFORMIO",)
MAX_HOSTS = 6   # the firmware's AC_MAX_HOSTS: blocks on the display
DEVICE_KEY_FILE = "~/.config/agent-control/device_key"
# A host's label goes into row keys, the display and Prometheus labels; its target into an ssh command line,
# where a leading "-" would be read as an option.
LABEL = re.compile(r'\A[^\s"\\=,]+\Z')
TARGET = re.compile(r"\A[A-Za-z0-9_.@:%\[\]/][A-Za-z0-9_.@:%\[\]/-]*\Z")
LAUNCHER_ID = re.compile(r"\A[A-Za-z0-9._-]+\Z")   # the launcher's name goes into a shell command
# The hub machine's time zone goes to the display as a POSIX TZ string, for its clock: at most 63 characters, of
# those such a string is written in.
POSIX_TZ = re.compile(r"\A[A-Za-z0-9<>+\-,./:]{1,63}\Z")
ZONEINFO = "/usr/share/zoneinfo"
LOCALTIME = "/etc/localtime"


class SettingsError(ValueError):
    """A setting the hub cannot run with; the message names it."""


@dataclass(frozen=True)
class Settings:
    device_key: str
    hosts: tuple = ()                    # (label, target) per host, in display order; target fleet.LOCAL or an ssh destination
    interval: float = 3.0                # seconds between probe reports
    prometheus: str = ""                 # base URL; empty: no usage gauges
    usage_labels: dict = field(default_factory=lambda: dict(fleet.USAGE_LABELS))
    new_session_host: tuple = None       # (label, target) whose desktop the display's "+" opens a session on; None: no "+"
    new_session_launcher: str = ""
    focus_command: str = ""              # empty: a tap only highlights the row
    focus_commands: dict = field(default_factory=dict)  # label -> its own focus command, in place of focus_command; "": none
    claude: str = ""                     # the CLI that writes to-do lines; empty: none
    todo_dir: str = "~/.cache/agent-control/todo"
    control_dir: str = CONTROL_DIR
    protect_status: bool = False         # /healthz and /metrics need the device key too
    timezone: str = ""                   # POSIX TZ string for the display's clock; empty: not known, not sent
    port: int = 8767                     # run.sh's: where uvicorn listens
    bind: str = "0.0.0.0"

    def __post_init__(self):
        if not self.device_key:
            raise SettingsError("a device key is required")
        if not 1 <= len(self.hosts) <= MAX_HOSTS:
            raise SettingsError(f"AGENT_CONTROL_HOSTS must list 1 to {MAX_HOSTS} machines (the display's blocks), not {len(self.hosts)}")
        for label, target in self.hosts + ((self.new_session_host,) if self.new_session_host else ()):
            check_host(label, target)
        labels = [label for label, _ in self.hosts]
        if len(set(labels)) != len(labels):
            raise SettingsError(f"AGENT_CONTROL_HOSTS names a machine twice: {', '.join(labels)}")
        shown = [fleet.display_text(label, fleet.HOST_CHARS) for label in labels]
        alike = [label for label, text in zip(labels, shown) if shown.count(text) > 1]
        if alike:  # the display filters by what it shows, so a tap on one of these would list them all
            log.warning("AGENT_CONTROL_HOSTS: %s look the same on the display, which has room for %d characters; "
                        "give them labels that differ sooner (LABEL=target)", " and ".join(alike), fleet.HOST_CHARS)
        if set(self.focus_commands) - set(labels):
            raise SettingsError(f"a focus command for a host not in AGENT_CONTROL_HOSTS: {', '.join(sorted(set(self.focus_commands) - set(labels)))}")
        if not (math.isfinite(self.interval) and self.interval > 0):
            raise SettingsError(f"AGENT_CONTROL_INTERVAL must be a number of seconds above 0, not {self.interval}")
        if self.prometheus and not re.match(r"\Ahttps?://\S+\Z", self.prometheus):
            raise SettingsError(f"AGENT_CONTROL_PROMETHEUS must be an http:// or https:// URL, not {self.prometheus!r}")
        if self.new_session_host and not LAUNCHER_ID.match(self.new_session_launcher):
            raise SettingsError("AGENT_CONTROL_NEW_SESSION_LAUNCHER must be a desktop launcher's id (letters, digits, . _ -) "
                                f"when AGENT_CONTROL_NEW_SESSION_HOST is set, not {self.new_session_launcher!r}")
        if self.timezone and not POSIX_TZ.match(self.timezone):
            raise SettingsError("AGENT_CONTROL_TIMEZONE must be a POSIX TZ string such as GMT0BST,M3.5.0/1,M10.5.0 "
                                f"(at most 63 of A-Z a-z 0-9 < > + - , . / :), not {self.timezone!r}")
        if not 0 < self.port < 65536:
            raise SettingsError(f"AGENT_CONTROL_PORT must be a port number, not {self.port}")
        if not self.bind:
            raise SettingsError("AGENT_CONTROL_BIND must not be empty")

    def focus_command_for(self, label):
        return self.focus_commands.get(label, self.focus_command)

    @classmethod
    def from_env(cls, environ=None, local_name=None):
        """Settings from the environment (os.environ unless given). `local_name` is this machine's short host name,
        which a plain host name is compared with to decide whether it is probed here; looked up when not given."""
        environ = os.environ if environ is None else environ
        local_name = local_name or socket.gethostname().split(".")[0]

        def get(name, default=""):  # set but empty is the default, as run.sh's ${...:-default} takes it
            return (environ.get(PREFIX + name) or "").strip() or default

        hosts = tuple(parse_host(entry, local_name) for entry in get("HOSTS", local_name).split(",") if entry.strip())
        windows = environ.get(PREFIX + "USAGE_WINDOWS")
        focus_variables = {focus_variable(label): label for label, _ in hosts}
        if len(focus_variables) < len({label for label, _ in hosts}):  # the same label twice is complained of below
            raise SettingsError(f"two hosts' labels give the same {PREFIX}FOCUS_COMMAND_<LABEL> name: {', '.join(label for label, _ in hosts)}")
        warn_unknown(environ, focus_variables)
        return cls(
            device_key=read_device_key(environ),
            hosts=hosts,
            interval=number(get("INTERVAL", "3"), "INTERVAL", float),
            prometheus=get("PROMETHEUS").rstrip("/"),
            usage_labels=dict(fleet.USAGE_LABELS) if windows is None else usage_labels_from(windows),
            new_session_host=new_session_host(get("NEW_SESSION_HOST"), hosts, local_name),
            new_session_launcher=get("NEW_SESSION_LAUNCHER"),
            focus_command=get("FOCUS_COMMAND"),
            focus_commands={label: environ[name].strip() for name, label in focus_variables.items() if name in environ},
            claude=environ[PREFIX + "CLAUDE"] if PREFIX + "CLAUDE" in environ else (find_claude() or ""),
            timezone=get("TIMEZONE") or system_tz(environ.get("TZ")),
            protect_status=switch(get("PROTECT_STATUS", "0"), "PROTECT_STATUS"),
            port=number(get("PORT", "8767"), "PORT", int),
            bind=get("BIND", "0.0.0.0"),
        )


def parse_host(entry, local_name):
    """One AGENT_CONTROL_HOSTS entry as (label, target). "LABEL=target": shown as LABEL, its sessions on `target`, an
    ssh destination or "local" (this machine). A plain "name" is both: probed here when it is this machine's short
    host name, and over `ssh name` otherwise."""
    label, sep, target = (part.strip() for part in entry.partition("="))
    if not sep:
        target = fleet.LOCAL if label == local_name else label
    check_host(label, target)
    return label, target


def new_session_host(named, hosts, local_name):
    """AGENT_CONTROL_NEW_SESSION_HOST: one of the hosts' labels, or a host given as an AGENT_CONTROL_HOSTS entry is."""
    if not named:
        return None
    return next((host for host in hosts if host[0] == named), None) or parse_host(named, local_name)


def focus_variable(label):
    """The variable that gives one host a focus command of its own: AGENT_CONTROL_FOCUS_COMMAND_<LABEL>, the label in
    capitals with anything but a letter or digit as "_" (DEVBOX, MY_LAPTOP)."""
    return f"{PREFIX}FOCUS_COMMAND_{re.sub(r'[^A-Z0-9]', '_', label.upper())}"


def check_host(label, target):
    if not LABEL.match(label) or not fleet.display_text(label, fleet.HOST_CHARS):
        raise SettingsError(f"{label!r} cannot be a host's label: use letters and digits, without spaces, quotes, = or ,")
    if not TARGET.match(target):
        raise SettingsError(f"{target!r} (host {label}) is not an ssh destination (alias, user@host or address) or \"local\"")


def number(text, name, kind):
    try:
        return kind(text)
    except ValueError:
        raise SettingsError(f"AGENT_CONTROL_{name} must be a number, not {text!r}") from None


def system_tz(tz=None, zoneinfo=ZONEINFO, localtime=LOCALTIME):
    """This machine's time zone as a POSIX TZ string ("GMT0BST,M3.5.0/1,M10.5.0"): the footer line that a version 2
    or later TZif file ends with, of the zone $TZ (`tz`) names, else of /etc/localtime. "" when it cannot be told."""
    name = (tz or "").lstrip(":")
    path = pathlib.Path(name if name.startswith("/") else f"{zoneinfo}/{name}") if name else pathlib.Path(localtime)
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    if not data.startswith(b"TZif") or data[4:5] in (b"", b"\0") or not data.endswith(b"\n"):
        return ""
    footer = data[:-1].rpartition(b"\n")[2].decode("ascii", "replace")
    return footer if POSIX_TZ.match(footer) else ""


def switch(text, name):
    if text not in ("0", "1"):
        raise SettingsError(f"AGENT_CONTROL_{name} must be 1 (on) or 0 (off), not {text!r}")
    return text == "1"


def usage_labels_from(text):
    """AGENT_CONTROL_USAGE_WINDOWS, "seven_day=WEEK,five_hour=5H": the allowance windows to show, in order, and their
    labels, each cut to what the display's gauge holds. Empty: no gauges."""
    labels = {}
    for part in filter(str.strip, text.split(",")):
        window, sep, label = (piece.strip() for piece in part.partition("="))
        if not (sep and window and label):
            raise SettingsError(f"AGENT_CONTROL_USAGE_WINDOWS: {part.strip()!r} is not window=LABEL")
        labels[window] = label[:fleet.USAGE_LABEL_CHARS]
    return labels


def read_device_key(environ):
    """AGENT_CONTROL_DEVICE_KEY when set; otherwise the contents of AGENT_CONTROL_DEVICE_KEY_FILE."""
    key = environ.get(PREFIX + "DEVICE_KEY", "").strip()
    if key:
        return key
    path = pathlib.Path(environ.get(PREFIX + "DEVICE_KEY_FILE") or DEVICE_KEY_FILE).expanduser()  # empty: the default
    try:
        key = path.read_text().strip()
    except OSError as exc:
        raise SettingsError(f"no device key: set AGENT_CONTROL_DEVICE_KEY, or put one in {path} ({exc.strerror})") from None
    if not key:
        raise SettingsError(f"no device key: {path} is empty")
    return key


def warn_unknown(environ, extra=()):
    """Logs a warning for each AGENT_CONTROL_* variable that is not a setting (nor one of `extra`, the names that
    depend on the hosts), with the setting it most resembles."""
    known = sorted({*SETTINGS, *ELSEWHERE, *(name[len(PREFIX):] for name in extra)})
    for name in sorted(n for n in environ if n.startswith(PREFIX) and n[len(PREFIX):] not in known):
        close = difflib.get_close_matches(name[len(PREFIX):], known, n=1)  # without the prefix, which every name shares
        log.warning("%s is not a setting of the hub and is ignored%s", name, f" (did you mean {PREFIX}{close[0]}?)" if close else "")

#!/usr/bin/env python3
"""The board's settings: secrets.ini read as it is written, checked, and turned into
the C header the firmware is built with (settings_header.py does that at each build);
and the same settings changed on a running board, over the network.

    board_settings.py check [secrets.ini]        say what is wrong with the file, if anything
    board_settings.py get NAME [secrets.ini]     print one setting
    board_settings.py value NAME                 check one value, read from standard input
    board_settings.py header DIR [secrets.ini]   write the C header into DIR
    board_settings.py push --host BOARD [--key KEY] [--restart] NAME=VALUE ...
                                                 store settings on a running board (POST /settings)

A value is everything after the "=" with the spaces at its two ends taken off, and
nothing in it is special: no quoting, no escapes, no comment after it. The values in
secrets.ini are what a board starts with; what is pushed to it (or typed into its own
page) is kept on the board and wins over them. Stdlib only, so it runs under
PlatformIO's own Python, and on Python 3.8.
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request

DEFAULT_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "secrets.ini")
HEADER_NAME = "ac_settings.h"
DEVICE_KEY_MAX = 128  # every buffer on the board that holds the key is sized from this (AC_DEVICE_KEY_MAX)

# name: (kind, low, high, the value when secrets.ini leaves it out). low and high are a text's
# length in bytes, or a number's own bounds. The firmware checks what reaches it over the network
# by the same rules (../shared/settings_rules.c, with these bounds from the header):
# test_board_settings.py runs both on the same values.
SETTINGS = {
    "wifi_ssid": ("text", 1, 32, ""),
    "wifi_password": ("text", 8, 63, ""),
    "hub_url": ("hub_url", 1, 100, ""),
    "device_key": ("printable", 1, DEVICE_KEY_MAX, ""),
    "hostname": ("hostname", 1, 32, "agent-display"),
    "timezone": ("printable", 1, 63, "auto"),
    "rotate_180": ("number", 0, 1, "0"),
    "leds_gpio": ("number", -1, 48, "-1"),
    "leds_reversed": ("number", 0, 1, "0"),
}
# Left empty in secrets.ini, these make a generic image: the board opens its own Wi-Fi
# network and asks for them on its page. An empty timezone is "auto": the hub's.
MAY_BE_EMPTY = ("wifi_ssid", "wifi_password", "hub_url", "device_key")

WHAT = {
    "wifi_ssid": "a Wi-Fi name",
    "wifi_password": "a WPA2 or WPA3 password",
    "hub_url": "a hub address",
}


class SettingsError(Exception):
    """What is wrong with the settings, one problem per line."""


def problem(name, value):
    """What is wrong with this value for the setting NAME, or None. Empty never does."""
    kind, low, high, _ = SETTINGS[name]
    size = len(value.encode("utf-8"))
    if kind == "number":
        if not re.fullmatch(r"-?[0-9]+", value) or not low <= int(value) <= high:
            return "must be a whole number from %d to %d" % (low, high)
    elif kind == "hub_url":
        if not re.fullmatch(r"https?://[\x21-\x2e\x30-\x7e]+", value):
            return "must be http://address:port (or https://), with no path after it and no spaces"
    elif kind == "hostname":
        if not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?", value) or not low <= size <= high:
            return "must be %d to %d letters, digits and hyphens, with no hyphen at either end" % (low, high)
    elif kind == "printable":
        if not re.fullmatch(r"[\x21-\x7e]+", value) or not low <= size <= high:
            if name == "timezone":
                return ("must be auto (the hub's) or a POSIX TZ string such as UTC0 or CET-1CEST,M3.5.0,M10.5.0/3, "
                        "of at most %d characters" % high)
            return "must be %d to %d letters, digits and punctuation, with no spaces" % (low, high)
    if kind != "number" and not low <= size <= high:
        return "is %d bytes long, and %s is %d to %d" % (size, WHAT.get(name, "it"), low, high)
    return None


def read(path=DEFAULT_PATH):
    """The settings in the file at PATH, checked, with the ones it leaves out filled in."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        raise SettingsError(
            "%s is not there. Either run ../install.sh firmware, which asks for what goes in it,\n"
            "or copy secrets.ini.example to secrets.ini and fill it in." % path)
    except UnicodeDecodeError:
        raise SettingsError("%s is not UTF-8 text." % path)
    values, problems = {}, []
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line[0] in ";#" or line == "[secrets]":
            continue
        name, equals, value = line.partition("=")
        name, value = name.strip(), value.strip()
        where = "%s line %d" % (os.path.basename(path), number)
        if not equals:
            problems.append("%s: not a comment, and not name = value" % where)
        elif name not in SETTINGS:
            problems.append("%s: there is no setting called %r (there are: %s)" % (where, name, ", ".join(SETTINGS)))
        elif name in values:
            problems.append("%s: %s is set twice" % (where, name))
        else:
            if name == "timezone" and not value:
                value = "auto"
            values[name] = value
            wrong = None if name in MAY_BE_EMPTY and not value else problem(name, value)
            if wrong:
                problems.append("%s: %s %s" % (where, name, wrong))
    for name, (_, _, _, default) in SETTINGS.items():
        values.setdefault(name, default)
    if bool(values["wifi_ssid"]) != bool(values["wifi_password"]):
        problems.append("%s: wifi_ssid and wifi_password go together: both set, or both empty" % os.path.basename(path))
    if problems:
        raise SettingsError("\n".join(problems))
    return values


def c_string(value):
    """VALUE as a C string literal, whatever is in it."""
    out = []
    for byte in value.encode("utf-8"):
        char = chr(byte)
        out.append(char if byte < 128 and char.isalnum() or char in " _-.,:/+=@~^*!#%&()[]{}<>|;$`'" else "\\%03o" % byte)
    return '"%s"' % "".join(out)


def header(values):
    """The C header that gives the firmware these settings as AC_<NAME> macros, the defaults
    a board starts from, and each one's bounds as AC_<NAME>_MIN and AC_<NAME>_MAX."""
    lines = ["/* Made from secrets.ini at each build (tools/board_settings.py): change that file, not this one. */",
             "#pragma once"]
    for name, (kind, low, high, _) in SETTINGS.items():
        macro = "AC_" + name.upper()
        lines.append("#define %s %s" % (macro, values[name] if kind == "number" else c_string(values[name])))
        lines.append("#define %s_MIN %d" % (macro, low))
        lines.append("#define %s_MAX %d" % (macro, high))
    return "\n".join(lines) + "\n"


def write_header(values, directory):
    """Writes the header into DIRECTORY, leaving a file that already says the same
    alone so that nothing is recompiled for it. Returns its path."""
    path = os.path.join(directory, HEADER_NAME)
    text = header(values)
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return path
    except (FileNotFoundError, UnicodeDecodeError):
        pass
    os.makedirs(directory, exist_ok=True)
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(text)
    return path


def push(argv):
    """push --host BOARD [--key KEY] [--restart] NAME=VALUE ...: every value checked here first,
    then all of them sent in one POST /settings, which the board checks again and keeps."""
    parser = argparse.ArgumentParser(prog="board_settings.py push", description=push.__doc__)
    parser.add_argument("--host", required=True, help="the board: agent-display.local, an IP, or either with :port")
    parser.add_argument("--key", help="the board's device key (default: $DEVICE_KEY, else secrets.ini's)")
    parser.add_argument("--restart", action="store_true", help="restart the board once they are stored")
    parser.add_argument("settings", nargs="+", metavar="NAME=VALUE")
    args = parser.parse_args(argv)
    values, problems = {}, []
    for item in args.settings:
        name, equals, value = item.partition("=")
        if not equals:
            problems.append("%r is not NAME=VALUE" % item)
        elif name not in SETTINGS:
            problems.append("there is no setting called %r (there are: %s)" % (name, ", ".join(SETTINGS)))
        elif name in values:
            problems.append("%s is given twice" % name)
        else:
            values[name] = value
            wrong = problem(name, value)
            if wrong:
                problems.append("%s %s" % (name, wrong))
    if problems:
        raise SettingsError("\n".join(problems))
    key = args.key if args.key is not None else os.environ.get("DEVICE_KEY")
    if key is None and os.path.isfile(DEFAULT_PATH):
        key = read(DEFAULT_PATH)["device_key"]
    url = "http://%s/settings%s" % (args.host, "?restart=1" if args.restart else "")
    request = urllib.request.Request(url, data=json.dumps(values).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json"})
    if key:  # none: only a board that has no device key yet takes it
        request.add_header("Authorization", "Bearer " + key)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # a LAN address: never by way of a proxy
    try:
        with opener.open(request, timeout=10) as response:
            answer = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        said = error.read().decode("utf-8", "replace").strip()
        if error.code == 401:
            raise SettingsError("%s refuses the device key (give the board's own with --key): %s" % (args.host, said))
        raise SettingsError("%s answered %d: %s" % (args.host, error.code, said))
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise SettingsError("no answer from %s: %s" % (args.host, getattr(error, "reason", error)))
    changed = answer.get("changed") or []
    print("%s: %s" % (args.host, "changed " + ", ".join(changed) if changed else "nothing changed"))
    if answer.get("restarting"):
        print("%s: restarting" % args.host)
    elif answer.get("restart_needed"):
        print("%s: takes effect at its next restart (push again with --restart, or POST /settings?restart=1)" % args.host)
    return answer


def main(argv):
    try:
        if len(argv) in (2, 3) and argv[1] == "check":
            read(*argv[2:])
        elif len(argv) in (3, 4) and argv[1] == "get" and argv[2] in SETTINGS:
            sys.stdout.buffer.write((read(*argv[3:])[argv[2]] + "\n").encode("utf-8"))  # UTF-8 whatever the locale
            sys.stdout.flush()
        elif len(argv) == 3 and argv[1] == "value" and argv[2] in SETTINGS:
            try:
                value = sys.stdin.buffer.read().decode("utf-8").rstrip("\n")
            except UnicodeDecodeError:
                raise SettingsError("it is not UTF-8 text")
            wrong = problem(argv[2], value)
            if wrong:
                raise SettingsError("it %s" % wrong)
        elif len(argv) in (3, 4) and argv[1] == "header":
            write_header(read(*argv[3:]), argv[2])
        elif len(argv) >= 2 and argv[1] == "push":
            push(argv[2:])
        else:
            sys.exit(__doc__.strip())
    except SettingsError as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main(sys.argv)

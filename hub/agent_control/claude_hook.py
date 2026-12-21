#!/usr/bin/env python3
"""Adds the Agent Control hook to this machine's Claude Code settings, so that the row of a
session stopped at a permission prompt or a question can say what it is asking.

    python3 claude_hook.py                          add it (or bring it up to date)
    python3 claude_hook.py --remove                 take it out again
    python3 claude_hook.py --check                  say whether it is there; change nothing (exit 3: it is not)
    python3 claude_hook.py --show                   print the settings block; change nothing
    ssh <machine> python3 - < claude_hook.py        the same on another machine

Claude Code writes a pending tool call to the session's transcript only once the person
has answered, so the probe cannot read there what a waiting session waits for. The hook
is Claude Code's own PermissionRequest event, which runs when a permission prompt or a
question is about to be shown: its command saves what Claude Code hands it (the session,
the tool, the tool's input) to ~/.cache/agent-control/asked/<pid>.json, readable by you
only, where probe.py picks it up. It runs in the background, prints nothing and decides
nothing, so the prompt appears as it always does. Sessions already running take up a
change to the settings by themselves.

The settings file is $CLAUDE_CONFIG_DIR/settings.json, or ~/.claude/settings.json. The
file as it was is kept beside it as settings.json.before-agent-control, as private as
the file itself.

Standard library only, in one file, on Python 3.8 or later, like probe.py.
"""
import argparse
import json
import os
import sys

EVENT = "PermissionRequest"
MARK = "agent-control/asked"   # in the command of every version of the hook: how one already there is known
# Written under another name and moved into place, so the probe never reads half a file. $PPID is the Claude Code
# process, so a session has one file, replaced each time it asks; the probe goes by the session_id inside.
COMMAND = 'umask 077; d="$HOME/.cache/agent-control/asked"; mkdir -p "$d" && cat > "$d/.$$" && mv "$d/.$$" "$d/$PPID.json"'
HOOK = {"type": "command", "command": COMMAND, "async": True}
BLOCK = {"hooks": {EVENT: [{"hooks": [HOOK]}]}}
BACKUP_SUFFIX = ".before-agent-control"
NOT_THERE = 3   # --check's exit code: not 1 or 2, which are a refusal and a wrong option, nor ssh's 255


class Refused(Exception):
    """The settings are not in a shape this can safely change."""


def settings_path():
    return os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"), "settings.json")


def _ours(hook):
    return isinstance(hook, dict) and MARK in str(hook.get("command", ""))


def _groups(settings):
    """The settings' list of matcher groups for EVENT, made if absent."""
    if not isinstance(settings, dict):
        raise Refused("it does not hold a JSON object")
    hooks = settings.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise Refused('its "hooks" is not an object')
    groups = hooks.setdefault(EVENT, [])
    if not isinstance(groups, list) or not all(isinstance(g, dict) and isinstance(g.get("hooks", []), list) for g in groups):
        raise Refused(f'its "hooks" for {EVENT} are not a list of matcher groups')
    return groups


def without(settings):
    """Takes the hook out of `settings`, and what that leaves empty with it. True when there was one."""
    groups, found = _groups(settings), False
    for group in list(groups):
        hooks = group.get("hooks", [])
        kept = [h for h in hooks if not _ours(h)]
        if len(kept) == len(hooks):
            continue
        found = True
        if kept:
            group["hooks"] = kept
        else:
            groups.remove(group)
    if not groups:
        del settings["hooks"][EVENT]
    if not settings["hooks"]:
        del settings["hooks"]
    return found


def add(settings):
    """Puts the hook into `settings`, in place of an earlier version of it. True when that changed them."""
    if [h for group in _groups(settings) for h in group.get("hooks", []) if _ours(h)] == [HOOK]:
        return False  # wherever it stands among the person's own
    without(settings)
    _groups(settings).append({"hooks": [dict(HOOK)]})
    return True


def _write(path, text, mode):
    """Puts `text` at `path` whole or not at all, readable only as `mode` allows from the first byte: settings
    can hold secrets, so neither the new file nor the copy of the old one is ever more open than the old one was."""
    part = f"{path}.{os.getpid()}.part"
    with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(part, mode)
    os.replace(part, path)


def _read(path):
    """The file's text, or None when there is no file; and the settings it holds."""
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except FileNotFoundError:
        text = None
    try:
        return text, json.loads(text) if text and text.strip() else {}
    except ValueError as exc:
        raise Refused(f"it is not valid JSON ({exc})")


def there(path):
    """Whether the settings file at `path` has the hook, as this version writes it."""
    return not add(_read(path)[1])


def change(path, remove=False):
    """Adds the hook to the settings file at `path`, or removes it. Returns what was done, in a few words."""
    path = os.path.realpath(path)  # a settings file that is a link (kept with other dotfiles, say) stays one
    text, settings = _read(path)
    changed = without(settings) if remove else add(settings)
    if not changed:
        return "was not there" if remove else "already there"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = os.stat(path).st_mode & 0o777 if text is not None else 0o600
    if text is not None:
        _write(path + BACKUP_SUFFIX, text, mode)
    _write(path, json.dumps(settings, indent=2, ensure_ascii=False) + "\n", mode)
    return "removed" if remove else "added"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--remove", action="store_true", help="take the hook out again")
    parser.add_argument("--check", action="store_true", help=f"say whether the hook is there (exit {NOT_THERE}: it is not) and change nothing")
    parser.add_argument("--show", action="store_true", help="print the settings block and change nothing")
    args = parser.parse_args(argv)
    if args.show:
        print(json.dumps(BLOCK, indent=2))
        return 0
    path = settings_path()
    try:
        if args.check:
            found = there(path)
            print(f"Agent Control hook {'already there' if found else 'not there'}: {path}")
            return 0 if found else NOT_THERE
        print(f"Agent Control hook {change(path, remove=args.remove)}: {path}")
    except Refused as exc:
        print(f"agent-control: {path} was left as it is: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

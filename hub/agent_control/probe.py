#!/usr/bin/env python3
"""Lists the Claude Code sessions alive on this host, as one JSON object per line.

    python3 probe.py                 one line, then exit
    python3 probe.py --interval 3    a line every 3 seconds until stdout closes

The session list is `claude agents --json`, the CLI's documented machine interface.
Whether a session has been used yet (`used`), its title and when it last wrote
(`activeAt`) come from its transcript, read as the Agent SDK's `get_session_info`
reads it (see transcript_facts). For a used session at rest
or waiting on the person, its transcript also gives its last turn (`reply`,
`replyId`), which the hub boils down to the line of what is left to do, and
`interrupted` when the person stopped that turn (Esc) before it finished: the CLI
lists such a session as idle, though it is waiting on them for what to do next.
What a session stopped at a permission prompt or a question is asking comes from the
Claude Code hook that claude_hook.py installs (see asked_calls): the transcript does
not hold it until the person has answered.
Every session also carries `cost`: what its transcript (and its subagents') records
of the tokens it has spent, weighted by price (see TOKEN_WEIGHTS).

Standard library only, in one file, on Python 3.8 or later: the hub runs it locally
with its own interpreter and on other hosts by piping it to `python3 -` over SSH,
so nothing has to be installed there but Claude Code (a Mac's own python3 is 3.9).
"""
import argparse
import datetime
import glob
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import unicodedata

CLAUDE_TIMEOUT_SECONDS = 15
# Where `claude` may be installed, tried in this order when it is not on PATH (a non-login SSH shell, a desktop
# launcher and a systemd unit have a bare one): the native installer's, Homebrew's (Apple silicon, then Intel), npm's
# global prefix (a user's own, then the system's), nvm's (newest Node first), Volta's, Bun's. desktop/agent-control-window
# runs on its own, so it keeps a copy of this and of find_claude; hub/tests/test_probe_find_claude.py keeps them the same.
CLAUDE_CANDIDATES = ("~/.local/bin/claude", "~/.claude/local/claude", "/opt/homebrew/bin/claude", "/usr/local/bin/claude",
                     "~/.npm-global/bin/claude", "/usr/bin/claude", "~/.nvm/versions/node/*/bin/claude", "~/.volta/bin/claude",
                     "~/.bun/bin/claude")

TURN_CHARS = 6000    # of what the session said in its last turn, the end is kept
PROMPT_CHARS = 600   # of the prompt that started the turn
TOOL_CHARS = 600     # of a tool call the session is waiting to make
AT_REST = ("idle", "waiting")
# The cost of a session in input-token equivalents: each kind of token weighted by its price relative to an
# uncached input token, so cache reads (a tenth) do not swamp the figure and output (five times) is not lost in it.
TOKEN_WEIGHTS = {"input_tokens": 1.0, "cache_5m": 1.25, "cache_1h": 2.0, "cache_read_input_tokens": 0.1, "output_tokens": 5.0}
CONFIG_DIR = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
_paths = {}          # sessionId -> its transcript's path, looked for again only once that file is gone
_facts = {}          # sessionId -> ((path, mtime, size), (title, activeAt) or None): read again only once the transcript changes
_costs = {}          # sessionId -> SessionCost: transcripts are read once, then only what has been added
_turns = {}          # sessionId -> ((activeAt, status, asked), (reply, replyId, interrupted)): a transcript is read again only once it or what is asked changes
# Where the Claude Code hook leaves what each session last stopped to ask its person: a file per Claude Code
# process, holding the hook's input as it was given (claude_hook.py has the hook, and writes to the same place).
ASKED_DIR = os.path.expanduser("~/.cache/agent-control/asked")
ASKED_FORGET_SECONDS = 60   # a file of no live session is removed once this old (a session a second old may not be listed yet)
ASKED_SLACK_SECONDS = 1     # a file's time may be kept to the second, a message's to the millisecond
_asked = {}          # path -> ((mtime, size), sessionId, tool name, tool input): a file is read again only once it changes
# The text of the user message the CLI writes when the person stops a turn: "[Request interrupted by user]", or
# "... for tool use]" when they turned down a tool call.
INTERRUPTED_MARK = "[Request interrupted by user"
# What transcript_facts reads of a transcript: this much of its start and of its end, as the Agent SDK does.
LITE_BYTES = 65536
# User messages that are not a prompt the person wrote (the SDK's list): command output, hook and IDE context, the
# interruption marker. A slash command is not one either, though its name stands in when nothing else was asked.
NOT_A_PROMPT = re.compile(r"^(?:<local-command-stdout>|<session-start-hook>|<tick>|<goal>|\[Request interrupted by user[^\]]*\]|"
                          r"\s*<ide_opened_file>[\s\S]*</ide_opened_file>\s*$|\s*<ide_selection>[\s\S]*</ide_selection>\s*$)")
COMMAND_NAME = re.compile(r"<command-name>(.*?)</command-name>")
PROMPT_TITLE_CHARS = 200


def find_claude():
    """CLAUDE_BIN when set; else `claude` on PATH; else the first of CLAUDE_CANDIDATES that can be run."""
    if os.environ.get("CLAUDE_BIN"):
        return os.environ["CLAUDE_BIN"]
    found = shutil.which("claude")
    if found:
        return found
    for candidate in CLAUDE_CANDIDATES:  # a pattern's matches newest version first: v22.11.0 before v22.9.1
        for path in sorted(glob.glob(os.path.expanduser(candidate)), key=lambda p: [int(n) for n in re.findall(r"\d+", p)], reverse=True):
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
    return None


def claude_env(claude):
    """The environment to run `claude` in: this one, with claude's own directory last on PATH. One that npm installed
    may be a script for the `node` beside it, which under nvm only a login shell has on its PATH."""
    return {**os.environ, "PATH": os.pathsep.join(filter(None, (os.environ.get("PATH", os.defpath), os.path.dirname(claude))))}


def list_sessions(claude):
    """The parsed `claude agents --json` array; raises on any failure."""
    done = subprocess.run([claude, "agents", "--json"], capture_output=True, text=True, timeout=CLAUDE_TIMEOUT_SECONDS,
                          stdin=subprocess.DEVNULL, env=claude_env(claude))
    if done.returncode != 0:
        raise RuntimeError(f"claude agents --json exited {done.returncode}: {done.stderr.strip()[:200]}")
    sessions = json.loads(done.stdout)
    if not isinstance(sessions, list):
        raise RuntimeError("claude agents --json did not print an array")
    return sessions


def _json_strings(text, key):
    """Each string value of `key` in `text`, found without parsing JSON, so that a line cut off by the start or end
    of what was read still gives up its fields. In the SDK's order: every "key":"value", then every "key": "value"."""
    for pattern in ('"%s":"' % key, '"%s": "' % key):
        at = text.find(pattern)
        while at >= 0:
            start = end = at + len(pattern)
            while end < len(text) and text[end] != '"':
                end += 2 if text[end] == "\\" else 1
            if end >= len(text):  # cut off before its closing quote
                break
            raw = text[start:end]
            try:
                yield json.loads('"' + raw + '"') if "\\" in raw else raw
            except ValueError:
                yield raw
            at = text.find(pattern, end + 1)


def _last_string(text, key):
    value = None
    for value in _json_strings(text, key):
        pass
    return value


def first_prompt(head):
    """The first prompt the person wrote, on one line, cut to PROMPT_TITLE_CHARS; failing that the name of the first
    slash command run; failing that "". Only whole lines of `head` are looked at."""
    command = ""
    for line in head.split("\n"):  # "\n" alone: a JSON string may hold a raw U+2028, which splitlines() would cut at
        if ('"type":"user"' not in line and '"type": "user"' not in line) or '"tool_result"' in line \
                or any(mark in line for mark in ('"isMeta":true', '"isMeta": true', '"isCompactSummary":true', '"isCompactSummary": true')):
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        message = entry.get("message") if isinstance(entry, dict) and entry.get("type") == "user" else None
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str):
            texts = [content]
        else:
            texts = [b["text"] for b in content or [] if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)] \
                if isinstance(content, list) else []
        for text in texts:
            text = text.replace("\n", " ").strip()
            named = COMMAND_NAME.search(text)
            if named:
                command = command or named.group(1)
            elif text and not NOT_A_PROMPT.match(text):
                return text if len(text) <= PROMPT_TITLE_CHARS else text[:PROMPT_TITLE_CHARS].rstrip() + "\u2026"
    return command


def transcript_facts(path):
    """(title, activeAt) of a transcript, or None for one that is empty, a subagent's (its first line marks it a
    sidechain) or holds nothing a session can be called by: what the Agent SDK's get_session_info gives as None,
    and with the title it gives as `summary`. Only the first and last LITE_BYTES are read, so a long transcript
    costs no more than a short one. The title is the newest of: the one the person set (/rename), the one the CLI
    generated, then the last prompt or summary recorded near the end, then the first prompt (see first_prompt).
    activeAt is the epoch second of the transcript's last write."""
    with open(path, "rb") as fh:
        st = os.fstat(fh.fileno())
        head = tail = fh.read(LITE_BYTES)
        if st.st_size > LITE_BYTES:
            fh.seek(st.st_size - LITE_BYTES)
            tail = fh.read(LITE_BYTES)
    if not head:
        return None
    head, tail = head.decode("utf-8", "replace"), tail.decode("utf-8", "replace")
    first_line = head.split("\n", 1)[0]
    if '"isSidechain":true' in first_line or '"isSidechain": true' in first_line:
        return None
    title = (_last_string(tail, "customTitle") or _last_string(head, "customTitle") or _last_string(tail, "aiTitle")
             or _last_string(head, "aiTitle") or _last_string(tail, "lastPrompt") or _last_string(tail, "summary")
             or first_prompt(head))
    return (title, int(st.st_mtime)) if title else None


def project_dir_name(cwd):
    """The directory under projects/ where the CLI files a session started in `cwd`: its real path with every
    character but a letter or digit made a dash. None for a path over 200 characters, whose name the CLI ends with
    a hash of its own (find_transcript looks through every project directory for those)."""
    try:
        cwd = os.path.realpath(cwd)
    except ValueError:  # a NUL in it
        return None
    name = re.sub(r"[^a-zA-Z0-9]", "-", unicodedata.normalize("NFC", cwd))
    return name if len(name) <= 200 else None


def find_transcript(session_id, cwd=None):
    """The path of a session's transcript, or None. Under the project directory of the session's own `cwd` first, as
    the SDK looks; else wherever the last call found it; else in any project directory (a session resumed from
    elsewhere, a path too long for a directory name), which is looked through only while it cannot be found."""
    path = _paths.get(session_id)
    own = project_dir_name(cwd) if cwd else None
    if own:
        candidate = os.path.join(CONFIG_DIR, "projects", own, session_id + ".jsonl")
        if os.path.isfile(candidate):
            path = candidate
    if not path or not os.path.isfile(path):
        found = glob.glob(os.path.join(glob.escape(CONFIG_DIR), "projects", "*", glob.escape(session_id) + ".jsonl"))
        path = found[0] if found else None
    if path:
        _paths[session_id] = path
    return path


def add_transcript_facts(session):
    """Adds `used` (the session has a transcript with something in it to call it by: a new session has none until
    its first prompt), and for a used session `title` and `activeAt` (see transcript_facts)."""
    sid = session.get("sessionId")
    if not sid:
        return
    path, stamp, facts = find_transcript(sid, session.get("cwd")), None, None
    if path:
        try:
            st = os.stat(path)
            stamp = (path, st.st_mtime_ns, st.st_size)
            known = _facts.get(sid)
            facts = known[1] if known and known[0] == stamp else transcript_facts(path)
        except OSError:
            stamp = facts = None
    _facts[sid] = (stamp, facts)
    session["used"] = facts is not None
    if facts:
        session["title"], session["activeAt"] = facts


def request_cost(usage):
    """One API request's usage block, weighted by TOKEN_WEIGHTS."""
    written = usage.get("cache_creation_input_tokens") or 0
    hour = (usage.get("cache_creation") or {}).get("ephemeral_1h_input_tokens") or 0
    counts = {"input_tokens": usage.get("input_tokens") or 0, "cache_5m": max(0, written - hour), "cache_1h": hour,
              "cache_read_input_tokens": usage.get("cache_read_input_tokens") or 0, "output_tokens": usage.get("output_tokens") or 0}
    return sum(TOKEN_WEIGHTS[k] * v for k, v in counts.items())


class SessionCost:
    """The running cost of one session over its transcript and its subagents' transcripts. Each file is read from
    where the last call stopped, whole lines only; a request written over several lines (one per content block,
    each repeating the usage) is counted once, by its request id."""

    def __init__(self, session_id):
        self.session_id = session_id
        self.offsets = {}   # path -> bytes consumed
        self.requests = set()
        self.total = 0.0

    def paths(self):
        main = find_transcript(self.session_id)
        if main:
            yield main
            yield from sorted(glob.glob(os.path.join(glob.escape(main[:-len(".jsonl")]), "subagents", "*.jsonl")))

    def update(self):
        for path in self.paths():
            try:
                with open(path, "rb") as fh:
                    fh.seek(self.offsets.get(path, 0))
                    data = fh.read()
            except OSError:
                continue
            end = data.rfind(b"\n") + 1  # a line still being written is read next time
            self.offsets[path] = self.offsets.get(path, 0) + end
            for line in data[:end].splitlines():
                if b'"usage"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                usage = (entry.get("message") or {}).get("usage") if isinstance(entry, dict) else None
                if entry.get("type") != "assistant" or not isinstance(usage, dict):
                    continue
                request = entry.get("requestId") or (entry.get("message") or {}).get("id") or entry.get("uuid")
                if request in self.requests:
                    continue
                self.requests.add(request)
                self.total += request_cost(usage)
        return int(self.total)


def add_cost(session):
    """Adds `cost` (see TOKEN_WEIGHTS) to a session whose transcript can be found."""
    sid = session.get("sessionId")
    if not sid:
        return
    tally = _costs.setdefault(sid, SessionCost(sid))
    try:
        cost = tally.update()
    except Exception:
        return
    if tally.offsets:
        session["cost"] = cost


def _blocks(content):
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content or [] if isinstance(b, dict)]


def _is_message(entry):
    """A user or assistant message of the conversation itself: not a subagent's, a teammate's or one the CLI added."""
    return entry.get("type") in ("user", "assistant") and not (entry.get("isSidechain") or entry.get("isMeta") or entry.get("teamName"))


def _is_prompt(entry):
    """A user message the person wrote, as opposed to a tool's result handed back to the model."""
    blocks = _blocks((entry.get("message") or {}).get("content"))
    return any(b.get("type") == "text" for b in blocks) and not any(b.get("type") == "tool_result" for b in blocks)


def _is_interruption(entry):
    """The marker the CLI writes when the person stops a turn: a user message of that text alone."""
    texts = [b.get("text", "").strip() for b in _blocks((entry.get("message") or {}).get("content")) if b.get("type") == "text"]
    return entry.get("type") == "user" and bool(texts) and all(t.startswith(INTERRUPTED_MARK) for t in texts)


def _messages_back(entries):
    """The conversation's messages from the newest back, along their parentUuid links. A compaction cuts that
    chain: its summary hangs off a compact boundary whose only link back is logicalParentUuid. The walk follows
    that link (the SDK's get_session_messages does not) and leaves the summary out, so a session compacted after
    its last turn (idle compaction does this to sessions left at rest) still gives the turn its person last saw."""
    by_uuid = {e["uuid"]: e for e in entries}
    entry = next((e for e in reversed(entries) if _is_message(e)), None)
    seen = set()
    while entry is not None and entry["uuid"] not in seen:
        seen.add(entry["uuid"])
        if _is_message(entry) and not entry.get("isCompactSummary"):
            yield entry
        link = "logicalParentUuid" if entry.get("type") == "system" and entry.get("subtype") == "compact_boundary" else "parentUuid"
        entry = by_uuid.get(entry.get(link))


def _epoch(stamp):
    """A transcript entry's timestamp ("2026-01-31T09:30:00.123Z") in epoch seconds; 0 for one that cannot be read."""
    try:
        return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except (AttributeError, TypeError, ValueError):
        return 0.0


def _call(name, tool_input):
    return f"[tool call {name}: {json.dumps(tool_input, ensure_ascii=False)[:TOOL_CHARS]}]"


def last_turn(entries, waiting=False, asked=None):
    """(text, id, interrupted) for the latest turn in a transcript's entries (file order): the prompt that started
    it, everything the session said since, and the tool calls of its final message (what a permission prompt or a
    question is about). The id is the uuid of its newest message. `interrupted` is true when the person stopped
    the turn and has said nothing since. None when there is no turn.

    `waiting` is for a session stopped at a permission prompt or a question, and `asked` is what the Claude Code
    hook recorded of the call it last stopped to ask about, if anything: (when in epoch nanoseconds, tool name,
    tool input). Claude Code (2.1.353) writes the message with that call when the person has answered, not
    before, so while the hook's record is newer than everything in the transcript it is the call being waited
    on: it ends the turn's text, and its time is added to the id (a second question in one turn is another
    thing to answer). Without such a record the turn is given only if the transcript itself ends on the call,
    as earlier versions wrote it: a reader without the call can only guess what is asked. None otherwise."""
    said, prompt, newest, interrupted, spoke, calls = [], None, None, False, False, []
    for entry in _messages_back(entries):
        if entry["type"] == "user":
            if _is_interruption(entry):
                interrupted = interrupted or newest is None
                said.append("[the user interrupted the session here]")
            elif _is_prompt(entry):
                prompt = entry
                break
            newest = newest or entry
            continue
        # its final message: the newest, or the one the person stopped (what it was about to do)
        final = not spoke and (newest is None or interrupted)
        spoke, newest = True, newest or entry
        for b in reversed(_blocks((entry.get("message") or {}).get("content"))):
            if b.get("type") == "text" and b.get("text", "").strip():
                said.append(b["text"].strip())
            elif b.get("type") == "tool_use" and final:
                calls.append(_call(b.get("name"), b.get("input")))
                said.append(calls[-1])
    newest = newest or prompt
    if newest is None:
        return None
    reply_id = newest["uuid"]
    if waiting and not interrupted:
        if asked and asked[0] / 1e9 + ASKED_SLACK_SECONDS >= _epoch(newest.get("timestamp")):
            # the hook's word on what is asked, not a call the transcript ends on (one made alongside it, say)
            said = [_call(asked[1], asked[2])] + [line for line in said if line not in calls]
            reply_id = f"{reply_id}+{asked[0]}"
        elif not calls:
            return None
    text = "\n\n".join(reversed(said))[-TURN_CHARS:]
    if prompt is not None:
        wanted = "\n".join(b.get("text", "") for b in _blocks(prompt["message"].get("content")) if b.get("type") == "text")
        text = f"USER ASKED:\n{wanted.strip()[:PROMPT_CHARS]}\n\nSESSION SAID:\n{text}"
    return text, reply_id, interrupted


def asked_calls(live):
    """What the Claude Code hook has recorded for each session in `live` (session ids): sessionId -> (when in epoch
    nanoseconds, tool name, tool input) of the call it last stopped to ask its person about. The hook writes its
    input, as Claude Code gives it (session_id, tool_name, tool_input), to a file per Claude Code process in
    ASKED_DIR each time a permission prompt or a question is about to be shown; the newest file of a session
    counts. Whether that call is still waiting for its answer is for last_turn to say. A file of a session that
    is no longer alive, or one that cannot be read, is removed once ASKED_FORGET_SECONDS old."""
    found, seen = {}, set()
    try:
        files = list(os.scandir(ASKED_DIR))
    except OSError:
        files = []
    for file in files:
        try:
            st = file.stat()
        except OSError:
            continue
        seen.add(file.path)
        known = _asked.get(file.path)
        if known is None or known[0] != (st.st_mtime_ns, st.st_size):
            sid = name = tool_input = None
            if file.name.endswith(".json") and not file.name.startswith("."):  # not one the hook is still writing
                try:
                    with open(file.path, encoding="utf-8", errors="replace") as fh:
                        record = json.load(fh)
                    sid, name, tool_input = record["session_id"], record["tool_name"], record.get("tool_input")
                except (OSError, ValueError, KeyError, TypeError):
                    sid = None
            known = _asked[file.path] = ((st.st_mtime_ns, st.st_size), sid, name, tool_input)
        _, sid, name, tool_input = known
        if isinstance(sid, str) and sid in live:
            if sid not in found or found[sid][0] < st.st_mtime_ns:
                found[sid] = (st.st_mtime_ns, name, tool_input)
        elif time.time() - st.st_mtime > ASKED_FORGET_SECONDS:
            try:
                os.unlink(file.path)
            except OSError:
                pass
    for path in [p for p in _asked if p not in seen]:
        del _asked[path]
    return found


def read_transcript(path):
    """The entries of a transcript that carry a uuid, in file order; a line still being written is skipped."""
    entries = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and isinstance(entry.get("uuid"), str):
                entries.append(entry)
    return entries


def add_last_turn(session, asked=None):
    """Adds `reply` and `replyId` to a used session that has stopped (at rest, or waiting on the person with what
    it is waiting on known: `asked`, its entry in asked_calls, or the end of its transcript), and `interrupted`
    when the person stopped its last turn."""
    if not session.get("used") or session.get("status") not in AT_REST:
        return
    waiting = session["status"] == "waiting"
    asked = asked if waiting else None
    sid, mark = session["sessionId"], (session.get("activeAt"), session.get("status"), asked and asked[0])
    known = _turns.get(sid)
    if known is None or known[0] != mark:
        path = find_transcript(sid, session.get("cwd"))
        try:
            turn = last_turn(read_transcript(path), waiting=waiting, asked=asked) if path else None
        except OSError:
            return
        known = _turns[sid] = (mark, turn)
    if known[1]:
        session["reply"], session["replyId"], interrupted = known[1]
        if interrupted:
            session["interrupted"] = True


def snapshot():
    out = {"host": socket.gethostname().split(".")[0], "at": int(time.time()), "home": os.path.expanduser("~"),
           "titles": True, "sessions": [], "error": None}
    claude = find_claude()
    if not claude:
        out["error"] = "claude CLI not found"
        return out
    try:
        out["sessions"] = [s for s in list_sessions(claude) if isinstance(s, dict)]
    except Exception as exc:  # the hub shows the host as not answering; say why
        out["error"] = str(exc)[:300]
        return out
    live = {s.get("sessionId") for s in out["sessions"]}
    asked = asked_calls(live)
    for session in out["sessions"]:
        try:
            add_transcript_facts(session)
            add_last_turn(session, asked.get(session.get("sessionId")))
            add_cost(session)
        except Exception as exc:  # one transcript of a shape not seen before: its row says less, the others are whole
            print(f"session {session.get('sessionId')}: {exc!r}", file=sys.stderr)
    for cache in (_paths, _facts, _turns, _costs):
        for sid in [k for k in cache if k not in live]:
            del cache[sid]
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--interval", type=float, default=0, help="seconds between lines; 0 prints one line and exits")
    args = parser.parse_args(argv)
    while True:
        started = time.monotonic()
        try:
            sys.stdout.write(json.dumps(snapshot(), separators=(",", ":")) + "\n")
            sys.stdout.flush()
        except BrokenPipeError:  # the hub went away
            return 0
        if args.interval <= 0:
            return 0
        time.sleep(max(0.2, args.interval - (time.monotonic() - started)))


if __name__ == "__main__":
    sys.exit(main())

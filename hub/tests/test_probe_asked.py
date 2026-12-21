"""What a session stopped at a permission prompt or a question is asking: the Claude Code hook that claude_hook.py
installs records it, and the probe reads it. Every session and transcript here is made up."""
import json
import os
import pathlib
import subprocess
import sys
import time

import pytest

from agent_control import claude_hook, probe

SID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
OTHER = "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff"
QUESTION = {"questions": [{"question": "Tea or coffee?", "header": "Drink", "options": [{"label": "Tea"}, {"label": "Coffee"}]}]}
T0 = 1795017386  # 2026-11-17 the made-up morning these sessions run on, in epoch seconds


def stamp(seconds):
    """A transcript timestamp `seconds` after T0, as the CLI writes one."""
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(T0 + int(seconds))) + ".%03dZ" % round(seconds % 1 * 1000)


def ns(seconds):
    return int((T0 + seconds) * 1e9)


def chain(*entries):
    """Transcript entries linked newest-to-oldest by parentUuid in the order given: (seconds after T0, type, content)."""
    out, parent = [], None
    for i, (at, type_, content) in enumerate(entries):
        out.append({"uuid": f"e{i}", "parentUuid": parent, "type": type_, "timestamp": stamp(at), "message": {"content": content}})
        parent = f"e{i}"
    return out


def test_a_waiting_session_asks_what_the_hook_last_recorded():
    """Claude Code has written only the prompt when the question appears: the hook's record ends the turn."""
    entries = chain((0, "user", "ask me which drink"))
    text, reply_id, interrupted = probe.last_turn(entries, waiting=True, asked=(ns(2.5), "AskUserQuestion", QUESTION))
    assert text == "USER ASKED:\nask me which drink\n\nSESSION SAID:\n[tool call AskUserQuestion: " + json.dumps(QUESTION) + "]"
    assert reply_id == f"e0+{ns(2.5)}" and not interrupted
    again = probe.last_turn(entries, waiting=True, asked=(ns(9), "AskUserQuestion", QUESTION))
    assert again[1] == f"e0+{ns(9)}"  # asked again in the same turn: another thing to answer
    assert probe.last_turn(entries, waiting=True) is None  # without the hook nothing says what is asked


def test_a_record_older_than_the_transcript_is_of_an_earlier_question():
    answered = chain((0, "user", "ask me which drink"),
                     (2, "assistant", [{"type": "tool_use", "name": "AskUserQuestion", "input": QUESTION}]),
                     (8, "user", [{"type": "tool_result", "content": "Tea"}]))
    assert probe.last_turn(answered, waiting=True, asked=(ns(2.5), "AskUserQuestion", QUESTION)) is None
    # a file's time kept to the whole second still counts as after a message written in that second
    same_second = chain((0.9, "user", "ask me which drink"))
    assert probe.last_turn(same_second, waiting=True, asked=(ns(0), "AskUserQuestion", QUESTION)) is not None
    no_time = [{k: v for k, v in e.items() if k != "timestamp"} for e in chain((0, "user", "ask me which drink"))]
    assert probe.last_turn(no_time, waiting=True, asked=(ns(-50), "Bash", {"command": "ls"})) is not None


def test_the_hooks_record_stands_in_for_a_call_the_transcript_ends_on():
    """A call made alongside the one that needs permission is in the transcript; the one waited on is not."""
    entries = chain((0, "user", "tidy up"), (1, "assistant", [{"type": "text", "text": "Reading, then deleting."}]),
                    (2, "assistant", [{"type": "tool_use", "name": "Read", "input": {"file_path": "notes.txt"}}]))
    text, reply_id, _ = probe.last_turn(entries, waiting=True, asked=(ns(3), "Bash", {"command": "rm -rf build"}))
    assert text == 'USER ASKED:\ntidy up\n\nSESSION SAID:\nReading, then deleting.\n\n[tool call Bash: {"command": "rm -rf build"}]'
    assert reply_id == f"e2+{ns(3)}"
    assert "Read" in probe.last_turn(entries, waiting=True)[0]  # no record: the transcript's own call, as before


def test_only_a_waiting_session_is_asked_anything():
    entries = chain((0, "user", "deploy it"), (1, "assistant", [{"type": "text", "text": "Deployed."}]))
    record = (ns(5), "Bash", {"command": "git push"})
    assert probe.last_turn(entries, asked=record) == ("USER ASKED:\ndeploy it\n\nSESSION SAID:\nDeployed.", "e1", False)
    stopped = entries + [{"uuid": "x", "parentUuid": "e1", "type": "user", "timestamp": stamp(2),
                          "message": {"content": [{"type": "text", "text": "[Request interrupted by user]"}]}}]
    text, reply_id, interrupted = probe.last_turn(stopped, waiting=True, asked=record)
    assert interrupted and reply_id == "x" and "git push" not in text


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A made-up home directory: where the hook's command writes, and where the probe then looks."""
    assert probe.ASKED_DIR == os.path.expanduser("~/.cache/agent-control/asked")
    monkeypatch.setattr(probe, "ASKED_DIR", str(tmp_path / ".cache" / "agent-control" / "asked"))
    monkeypatch.setattr(probe, "CONFIG_DIR", str(tmp_path / ".claude"))
    for cache in ("_asked", "_turns", "_paths"):
        monkeypatch.setattr(probe, cache, {})
    return tmp_path


def run_hook(home, session_id=SID, tool_name="AskUserQuestion", tool_input=QUESTION):
    """The hook's command as Claude Code runs it: through sh, with the event's JSON on its standard input."""
    given = {"session_id": session_id, "transcript_path": "/home/alice/.claude/projects/-home-alice-dev/x.jsonl", "cwd": "/home/alice/dev",
             "permission_mode": "default", "hook_event_name": "PermissionRequest", "tool_name": tool_name, "tool_input": tool_input}
    done = subprocess.run(["sh", "-c", claude_hook.COMMAND], input=json.dumps(given), capture_output=True, text=True,
                          env=dict(os.environ, HOME=str(home)), check=True)
    assert done.stdout == "" and done.stderr == ""  # anything printed could be read as a decision on the prompt


def test_the_probe_reads_what_the_hooks_command_writes(home):
    assert probe.asked_calls({SID}) == {}  # no hook has run: no directory yet
    run_hook(home)
    (file,) = pathlib.Path(probe.ASKED_DIR).iterdir()
    assert file.name == f"{os.getpid()}.json" and file.stat().st_mode & 0o777 == 0o600  # a file per process, the person's alone
    assert probe.asked_calls({SID}) == {SID: (file.stat().st_mtime_ns, "AskUserQuestion", QUESTION)}
    assert probe.asked_calls({OTHER}) == {} and file.exists()  # not a live session's, but too new to be thrown out
    run_hook(home, tool_name="Bash", tool_input={"command": "git push"})  # its next prompt takes the first one's place
    assert [f.name for f in pathlib.Path(probe.ASKED_DIR).iterdir()] == [file.name]
    assert probe.asked_calls({SID})[SID][1:] == ("Bash", {"command": "git push"})


def test_the_newest_record_of_a_session_counts_and_old_files_of_dead_sessions_go(home):
    asked = pathlib.Path(probe.ASKED_DIR)
    asked.mkdir(parents=True)
    old = time.time() - probe.ASKED_FORGET_SECONDS - 5

    def leave(name, content, mtime=None):
        (asked / name).write_text(content if isinstance(content, str) else json.dumps(content))
        if mtime:
            os.utime(asked / name, (mtime, mtime))

    leave("100.json", {"session_id": SID, "tool_name": "Bash", "tool_input": {"command": "old"}}, old)  # before it was resumed
    leave("200.json", {"session_id": SID, "tool_name": "Bash", "tool_input": {"command": "new"}})
    leave("300.json", {"session_id": OTHER, "tool_name": "Bash", "tool_input": {}}, old)               # that session has ended
    leave("400.json", "{half a", old)
    leave(".500", json.dumps({"session_id": SID, "tool_name": "Bash", "tool_input": {"command": "being written"}}))
    leave(".600", "left by a hook that was cut short", old)
    leave("700.json", ["not", "a", "record"])
    assert probe.asked_calls({SID})[SID][1:] == ("Bash", {"command": "new"})
    assert sorted(f.name for f in asked.iterdir()) == [".500", "100.json", "200.json", "700.json"]


def test_a_waiting_sessions_turn_is_read_again_when_the_hooks_record_arrives(home):
    project = home / ".claude" / "projects" / "-home-alice-dev"
    project.mkdir(parents=True)
    (project / f"{SID}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in chain((0, "user", "ask me which drink"))))

    def probed(status="waiting"):
        session = {"sessionId": SID, "used": True, "status": status, "activeAt": T0}
        probe.add_last_turn(session, probe.asked_calls({SID}).get(SID))
        return session

    assert "reply" not in probed()  # seen waiting a moment before the hook has written
    run_hook(home)
    session = probed()
    assert session["reply"].endswith("[tool call AskUserQuestion: " + json.dumps(QUESTION) + "]")
    assert session["replyId"].startswith("e0+") and probed()["replyId"] == session["replyId"]
    assert probed("idle")["replyId"] == "e0"  # at rest it is the turn as the transcript has it


@pytest.fixture
def settings(tmp_path):
    return tmp_path / "claude" / "settings.json"


def test_the_hook_is_added_once_beside_what_is_there_and_comes_out_again(settings):
    assert claude_hook.change(str(settings)) == "added"  # no settings file, nor its directory, yet
    assert json.loads(settings.read_text()) == claude_hook.BLOCK and not pathlib.Path(str(settings) + claude_hook.BACKUP_SUFFIX).exists()
    assert settings.stat().st_mode & 0o777 == 0o600 and list(settings.parent.iterdir()) == [settings]
    mine = {"model": "opus", "hooks": {"PermissionRequest": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "notify-send Claude"}]}],
                                       "Stop": [{"hooks": [{"type": "command", "command": "say done"}]}]}, "motto": "naïve café"}
    before = json.dumps(mine, indent=4, ensure_ascii=False)
    settings.write_text(before)
    settings.chmod(0o600)
    assert claude_hook.change(str(settings)) == "added"
    after = json.loads(settings.read_text())
    assert after["hooks"]["PermissionRequest"] == mine["hooks"]["PermissionRequest"] + [{"hooks": [claude_hook.HOOK]}]
    assert {k: v for k, v in after.items() if k != "hooks"} == {"model": "opus", "motto": "naïve café"} and after["hooks"]["Stop"] == mine["hooks"]["Stop"]
    assert list(after) == list(mine) and "naïve café" in settings.read_text() and settings.stat().st_mode & 0o777 == 0o600
    backup = pathlib.Path(str(settings) + claude_hook.BACKUP_SUFFIX)
    assert backup.read_text() == before and backup.stat().st_mode & 0o777 == 0o600  # no more open than the file it copies
    written = settings.read_text()
    assert claude_hook.change(str(settings)) == "already there" and settings.read_text() == written
    assert claude_hook.change(str(settings), remove=True) == "removed" and json.loads(settings.read_text()) == mine
    assert claude_hook.change(str(settings), remove=True) == "was not there"


def test_an_earlier_version_of_the_hook_is_replaced_and_a_hook_of_only_ours_leaves_nothing_behind(settings):
    settings.parent.mkdir()
    earlier = {"type": "command", "command": 'cat > "$HOME/.cache/agent-control/asked/$PPID.json"'}
    settings.write_text(json.dumps({"hooks": {"PermissionRequest": [{"hooks": [earlier, {"type": "command", "command": "true"}]}]}}))
    assert claude_hook.change(str(settings)) == "added"
    assert json.loads(settings.read_text())["hooks"]["PermissionRequest"] == [{"hooks": [{"type": "command", "command": "true"}]},
                                                                                {"hooks": [claude_hook.HOOK]}]
    settings.write_text(json.dumps(claude_hook.BLOCK))
    assert claude_hook.change(str(settings), remove=True) == "removed" and json.loads(settings.read_text()) == {}


@pytest.mark.parametrize("content, why", [("{not json", "not valid JSON"), ("[]", "JSON object"), ('{"hooks": []}', '"hooks" is not an object'),
                                          ('{"hooks": {"PermissionRequest": {}}}', "matcher groups")])
def test_settings_it_cannot_read_are_left_alone(settings, content, why):
    settings.parent.mkdir()
    settings.write_text(content)
    with pytest.raises(claude_hook.Refused, match=why):
        claude_hook.change(str(settings))
    assert settings.read_text() == content and list(settings.parent.iterdir()) == [settings]


def test_whether_the_hook_is_there_is_told_without_changing_anything(settings):
    assert not claude_hook.there(str(settings)) and not settings.parent.exists()
    assert claude_hook.change(str(settings)) == "added" and claude_hook.there(str(settings))
    later = json.loads(settings.read_text())
    later["hooks"]["PermissionRequest"].append({"hooks": [{"type": "command", "command": "notify-send Claude"}]})
    settings.write_text(json.dumps(later))  # one of the person's own, added after it
    assert claude_hook.there(str(settings)) and claude_hook.change(str(settings)) == "already there"
    settings.write_text(json.dumps({"hooks": {"PermissionRequest": [{"hooks": [{"type": "command", "command": "cat > agent-control/asked"}]}]}}))
    before = settings.read_text()
    assert not claude_hook.there(str(settings)) and settings.read_text() == before  # an earlier version: to be replaced


def test_a_settings_file_that_is_a_link_stays_one(settings, tmp_path):
    real = tmp_path / "dotfiles" / "claude-settings.json"
    real.parent.mkdir()
    real.write_text('{"model": "opus"}')
    settings.parent.mkdir()
    settings.symlink_to(real)
    assert claude_hook.change(str(settings)) == "added"
    assert settings.is_symlink() and json.loads(real.read_text())["hooks"] == claude_hook.BLOCK["hooks"]


def test_the_tool_as_it_is_piped_to_another_machine(tmp_path):
    """claude_hook.py as a script on the python3 an ssh command finds there: the standard library only."""
    source, env = pathlib.Path(claude_hook.__file__).read_text(), dict(os.environ, CLAUDE_CONFIG_DIR=str(tmp_path / "config"))

    def piped(*args):
        return subprocess.run([sys.executable, "-", *args], input=source, capture_output=True, text=True, env=env)

    assert json.loads(piped("--show").stdout) == claude_hook.BLOCK and not (tmp_path / "config").exists()
    assert piped("--check").returncode == claude_hook.NOT_THERE and not (tmp_path / "config").exists()
    done = piped()
    assert done.returncode == 0 and done.stdout == f"Agent Control hook added: {tmp_path}/config/settings.json\n"
    assert json.loads((tmp_path / "config" / "settings.json").read_text()) == claude_hook.BLOCK
    assert piped("--check").returncode == 0
    assert piped("--remove").stdout.startswith("Agent Control hook removed")
    (tmp_path / "config" / "settings.json").write_text("{oops")
    done = piped()
    assert done.returncode == 1 and done.stderr.startswith("agent-control: ") and "was left as it is" in done.stderr

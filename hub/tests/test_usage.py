"""The usage gauges' figures, from what `claude -p /usage` prints."""
import asyncio
import json
import logging
import stat
import sys
import time

import pytest

from agent_control import cli, fleet, usage
from agent_control.config import Settings
from agent_control.hub import Hub

# As Claude Code 2.1.353 prints it on a Max plan, shortened.
SAID = """You are currently using your subscription to power your Claude Code usage

Current session: 7% used · resets 3pm (Europe/London)
Current week (all models): 14% used · day 3 of 7 · resets Dec 26, 4pm (Europe/London)
Current week (Fable): 13% used · resets Dec 26, 4pm (Europe/London)

What's contributing to your usage?
Last 24h · 1386 requests · 54 sessions
  69%  Start fresh when you switch tasks · run /clear
"""


def fake_claude(tmp_path, answer, status=0):
    script = tmp_path / "claude"
    script.write_text(f"""#!{sys.executable}
import json, sys
json.dump({{"argv": sys.argv[1:], "stdin": sys.stdin.read()}}, open({str(tmp_path / 'call.json')!r}, "w"))
sys.stdout.buffer.write({answer.encode()!r})
sys.exit({status})
""")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


def test_each_window_is_read():
    assert usage.windows(SAID) == {"five_hour": 7, "seven_day": 14, "seven_day_fable": 13}
    assert usage.windows("Current week (Sonnet only): 2.5% used") == {"seven_day_sonnet": 2.5}


@pytest.mark.parametrize("text", ["", "You are using an API key", "Weekly allowance: 14%", "  69% used by Current session"])
def test_anything_else_gives_no_figures(text):
    assert usage.windows(text) == {}


def test_claude_is_asked_and_the_gauges_show_it(tmp_path):
    async def go():
        hub = Hub(Settings(device_key="k", hosts=(("devbox", fleet.LOCAL),), claude=fake_claude(tmp_path, SAID),
                           claude_dir=str(tmp_path / "work"), todo_lines=False))
        assert hub.body["usage"] == [] and "usage" in hub.jobs()
        await hub.usage.fetch()
        hub.publish()
        return hub
    hub = asyncio.run(go())
    call = json.loads((tmp_path / "call.json").read_text())
    assert call["argv"][0] == "-p" and "--no-session-persistence" in call["argv"] and call["stdin"] == "/usage"
    assert hub.body["usage"] == [{"label": "WEEK", "percent": 14}, {"label": "FABLE", "percent": 13}, {"label": "5H", "percent": 7}]
    assert len(hub.cli.own_pids) == 1  # so the run is not shown as a session


def test_no_labels_or_no_claude_means_no_gauges():
    hosts = (("devbox", fleet.LOCAL),)
    assert Hub(Settings(device_key="k", hosts=hosts, claude="unused", usage_labels={})).usage is None
    assert Hub(Settings(device_key="k", hosts=hosts)).usage is None


def test_figures_outlive_a_failed_try_then_age_out_and_a_failure_is_logged_once(tmp_path, caplog):
    async def go():
        gauges = usage.Usage(cli.Cli(fake_claude(tmp_path, SAID), tmp_path / "work"))
        await gauges.fetch()
        with caplog.at_level(logging.WARNING, logger="agent_control"):
            fake_claude(tmp_path, "Something else entirely")
            await gauges.fetch()
            await gauges.fetch()
            assert len(caplog.records) == 1
            fake_claude(tmp_path, "", status=1)
            await gauges.fetch()
        assert len(caplog.records) == 2
        return gauges
    gauges = asyncio.run(go())
    assert gauges.current(time.time())["seven_day"] == 14
    assert gauges.current(time.time() + usage.MAX_AGE_SECONDS + 1) is None

import logging

import pytest

from agent_control import config, fleet
from agent_control.config import Settings, SettingsError

KEY = "test-key"
LOCAL_NAME = "devbox"


def settings(**variables):
    """Settings from just these AGENT_CONTROL_* variables (a key, no to-do lines, unless given), on a hub machine named devbox."""
    environ = {"AGENT_CONTROL_DEVICE_KEY": KEY, "AGENT_CONTROL_CLAUDE": "", **{f"AGENT_CONTROL_{k}": v for k, v in variables.items()}}
    return Settings.from_env(environ, local_name=LOCAL_NAME)


def test_the_defaults():
    s = settings()
    assert s.hosts == (("devbox", fleet.LOCAL),)  # just this machine
    assert (s.interval, s.focus_command, s.port, s.bind) == (3.0, "", 8767, "0.0.0.0")
    assert s.usage_labels == fleet.USAGE_LABELS and s.new_session_host is None


def test_a_plain_name_is_label_and_ssh_destination_and_this_machines_own_is_probed_here():
    assert settings(HOSTS="devbox, laptop,buildbox").hosts == (("devbox", "local"), ("laptop", "laptop"), ("buildbox", "buildbox"))
    assert settings(HOSTS="DEVBOX").hosts == (("DEVBOX", "DEVBOX"),)  # compared as it is written, as it always was


def test_a_label_can_name_where_its_sessions_run():
    hosts = settings(HOSTS="DEVBOX=local,LAPTOP=alice@laptop.lan,NAS=10.0.0.7,BUILDBOX=devbox").hosts
    # "devbox" as a target is an ssh destination like any other: only the literal "local" means this machine
    assert hosts == (("DEVBOX", "local"), ("LAPTOP", "alice@laptop.lan"), ("NAS", "10.0.0.7"), ("BUILDBOX", "devbox"))


@pytest.mark.parametrize("hosts, complaint", [
    (",".join(f"h{i}" for i in range(7)), "1 to 6"),
    (" , ", "1 to 6"),
    ("laptop,BUILDBOX=x,laptop", "twice"),
    ("LAPTOP=-oProxyCommand=touch", "ssh destination"),
    ("LAPTOP=a b", "ssh destination"),
    ("LAPTOP=", "ssh destination"),
    ('LAP"TOP=laptop', "label"),
    ("=laptop", "label"),
])
def test_hosts_the_hub_cannot_use_stop_it(hosts, complaint):
    with pytest.raises(SettingsError, match=complaint):
        settings(HOSTS=hosts)


def test_an_empty_setting_is_its_default_as_run_sh_takes_it():
    s = settings(HOSTS="", INTERVAL="", PORT="", BIND=" ")
    assert (s.hosts, s.interval, s.port, s.bind) == ((("devbox", "local"),), 3.0, 8767, "0.0.0.0")


@pytest.mark.parametrize("name, value", [("INTERVAL", "0"), ("INTERVAL", "-1"), ("INTERVAL", "nan"), ("INTERVAL", "fast"),
                                         ("PORT", "70000"), ("PORT", "http")])
def test_bad_numbers_and_urls_stop_the_hub_naming_the_setting(name, value):
    with pytest.raises(SettingsError, match=f"AGENT_CONTROL_{name}"):
        settings(**{name: value})


def test_to_do_lines_can_be_switched_off_and_the_usage_gauges_stay(monkeypatch):
    monkeypatch.setattr(config, "find_claude", lambda: "/found/claude")
    assert (settings(CLAUDE="").claude, settings(CLAUDE="").todo_lines) == ("/found/claude", False)
    assert (settings(CLAUDE="/my/claude").claude, settings(CLAUDE="/my/claude").todo_lines) == ("/my/claude", True)
    found = Settings.from_env({"AGENT_CONTROL_DEVICE_KEY": KEY}, local_name=LOCAL_NAME)
    assert (found.claude, found.todo_lines) == ("/found/claude", True)


def test_usage_windows_can_be_chosen_and_relabelled_and_switched_off():
    assert settings(USAGE_WINDOWS="seven_day=WK, seven_day_opus = OPUS12 ").usage_labels == {"seven_day": "WK", "seven_day_opus": "OPUS1"}
    assert settings(USAGE_WINDOWS="").usage_labels == {}
    for bad in ("seven_day=WK,junk", "=X", "seven_day="):
        with pytest.raises(SettingsError, match="USAGE_WINDOWS"):
            settings(USAGE_WINDOWS=bad)


def test_the_device_key_comes_from_the_variable_or_the_file(tmp_path):
    key_file = tmp_path / "device_key"
    key_file.write_text("from-the-file\n")
    environ = {"AGENT_CONTROL_DEVICE_KEY_FILE": str(key_file), "AGENT_CONTROL_CLAUDE": ""}
    assert Settings.from_env(environ, local_name=LOCAL_NAME).device_key == "from-the-file"
    assert Settings.from_env({**environ, "AGENT_CONTROL_DEVICE_KEY": " given "}, local_name=LOCAL_NAME).device_key == "given"
    key_file.write_text("\n")
    with pytest.raises(SettingsError, match="is empty"):
        Settings.from_env(environ, local_name=LOCAL_NAME)
    with pytest.raises(SettingsError, match="no device key"):
        Settings.from_env({**environ, "AGENT_CONTROL_DEVICE_KEY_FILE": str(tmp_path / "missing")}, local_name=LOCAL_NAME)


def test_the_new_session_host_is_a_label_or_a_host_of_its_own():
    assert settings(HOSTS="DEVBOX=local,LAPTOP=laptop", NEW_SESSION_HOST="DEVBOX", NEW_SESSION_LAUNCHER="x").new_session_host == ("DEVBOX", "local")
    assert settings(NEW_SESSION_HOST="devbox", NEW_SESSION_LAUNCHER="x").new_session_host == ("devbox", "local")
    assert settings(NEW_SESSION_HOST="laptop", NEW_SESSION_LAUNCHER="x").new_session_host == ("laptop", "laptop")
    assert settings(NEW_SESSION_HOST="DESK=alice@desk", NEW_SESSION_LAUNCHER="x").new_session_host == ("DESK", "alice@desk")
    for launcher in ("", "x; touch /tmp/owned"):
        with pytest.raises(SettingsError, match="AGENT_CONTROL_NEW_SESSION_LAUNCHER"):
            settings(NEW_SESSION_HOST="devbox", NEW_SESSION_LAUNCHER=launcher)


def test_a_mistyped_setting_is_named_with_the_one_it_resembles(caplog):
    with caplog.at_level(logging.WARNING, logger="agent_control"):
        settings(HOST="laptop", FOCUS_COMAND="x", PLATFORMIO="/opt/pio", SOMETHING_ELSE="1")
    warnings = sorted(r.getMessage() for r in caplog.records)
    assert warnings == [
        "AGENT_CONTROL_FOCUS_COMAND is not a setting of the hub and is ignored (did you mean AGENT_CONTROL_FOCUS_COMMAND?)",
        "AGENT_CONTROL_HOST is not a setting of the hub and is ignored (did you mean AGENT_CONTROL_HOSTS?)",
        "AGENT_CONTROL_SOMETHING_ELSE is not a setting of the hub and is ignored",
    ]


def test_settings_made_directly_are_checked_too():
    with pytest.raises(SettingsError, match="device key"):
        Settings(device_key="", hosts=(("devbox", "local"),))
    with pytest.raises(SettingsError, match="ssh destination"):
        Settings(device_key=KEY, hosts=(("devbox", "-x"),))
    assert config.MAX_HOSTS == 6


def test_a_host_can_have_a_focus_command_of_its_own_or_none():
    s = settings(HOSTS="devbox,MY-MAC=mac.lan,buildbox", FOCUS_COMMAND="raise {pid}", FOCUS_COMMAND_MY_MAC="mac-raise {pid}",
                 FOCUS_COMMAND_BUILDBOX="")
    assert s.focus_commands == {"MY-MAC": "mac-raise {pid}", "buildbox": ""}
    assert [s.focus_command_for(label) for label, _ in s.hosts] == ["raise {pid}", "mac-raise {pid}", ""]
    assert config.focus_variable("my laptop.2") == "AGENT_CONTROL_FOCUS_COMMAND_MY_LAPTOP_2"


def test_a_focus_command_for_a_host_not_shown_is_warned_about(caplog):
    with caplog.at_level(logging.WARNING, logger="agent_control"):
        settings(HOSTS="devbox,laptop", FOCUS_COMMAND_LAPTOP="x", FOCUS_COMMAND_LAPTOPP="y")
    assert [r.getMessage() for r in caplog.records] == [
        "AGENT_CONTROL_FOCUS_COMMAND_LAPTOPP is not a setting of the hub and is ignored (did you mean AGENT_CONTROL_FOCUS_COMMAND_LAPTOP?)"]


def test_two_labels_that_share_a_focus_variable_stop_the_hub():
    with pytest.raises(SettingsError, match="FOCUS_COMMAND_<LABEL>"):
        settings(HOSTS="my-mac=a,my.mac=b")


def test_protecting_the_status_pages_is_1_or_0():
    assert settings().protect_status is False and settings(PROTECT_STATUS="1").protect_status is True
    with pytest.raises(SettingsError, match="AGENT_CONTROL_PROTECT_STATUS"):
        settings(PROTECT_STATUS="yes")


LONDON = "GMT0BST,M3.5.0/1,M10.5.0"


def tzif(footer, version=b"2"):
    """A TZif file as far as its footer goes: header, some binary data, then the POSIX TZ line."""
    return b"TZif" + version + b"\0" * 15 + b"\x01\x02\n\xff\x00" + b"\n" + footer + b"\n"


def test_the_hubs_time_zone_is_read_from_the_tzif_footer(tmp_path):
    zoneinfo = tmp_path / "zoneinfo"
    (zoneinfo / "Europe").mkdir(parents=True)
    (zoneinfo / "Europe" / "London").write_bytes(tzif(LONDON.encode()))
    localtime = tmp_path / "localtime"
    localtime.write_bytes(tzif(b"<+0530>-5:30"))
    tz = lambda name=None: config.system_tz(name, zoneinfo=str(zoneinfo), localtime=str(localtime))  # noqa: E731
    assert tz() == "<+0530>-5:30"                       # /etc/localtime when $TZ is not set
    assert tz("Europe/London") == tz(":Europe/London") == LONDON
    assert tz(str(zoneinfo / "Europe" / "London")) == LONDON
    assert tz("Nowhere/Atlantis") == ""
    for broken in (tzif(LONDON.encode(), version=b"\0"), tzif(b""), tzif(b"GMT0 BST; rm -rf"), b"not a zone file\n", b""):
        localtime.write_bytes(broken)
        assert tz() == ""


def test_the_time_zone_can_be_given_and_is_checked():
    assert settings(TIMEZONE="EST5EDT,M3.2.0,M11.1.0").timezone == "EST5EDT,M3.2.0,M11.1.0"
    for bad in ("Europe/London; reboot", "A" * 64, 'GMT0"'):
        with pytest.raises(SettingsError, match="AGENT_CONTROL_TIMEZONE"):
            settings(TIMEZONE=bad)


def test_an_empty_key_file_setting_means_the_default_file(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    key_file = tmp_path / ".config" / "agent-control" / "device_key"
    key_file.parent.mkdir(parents=True)
    key_file.write_text("the-default\n")
    environ = {"AGENT_CONTROL_DEVICE_KEY_FILE": "", "AGENT_CONTROL_CLAUDE": ""}
    assert Settings.from_env(environ, local_name=LOCAL_NAME).device_key == "the-default"


def test_labels_that_look_the_same_on_the_display_are_warned_about(caplog):
    with caplog.at_level(logging.WARNING, logger="agent_control"):
        settings(HOSTS="web-server-1,web-server-2,nas")
    assert "web-server-1 and web-server-2 look the same" in caplog.text and "nas" not in caplog.text

"""The hub's side of the contract with the display's firmware: fleet.py's limits against the buffers and
counts in firmware/shared/model.h, and its state names against the ones firmware/shared/fleet.c knows.
The firmware cuts whatever does not fit and leaves out a row in a state it does not know, so a mismatch
shows on the display as a clipped word or a missing session, never as an error: it is caught here."""
import pathlib
import re

from agent_control import config, fleet

SHARED = pathlib.Path(__file__).resolve().parents[2] / "firmware" / "shared"


def model_h():
    """The #defines of model.h as {name: int}, and its structs as {struct: {field: char buffer size}}."""
    text = (SHARED / "model.h").read_text()
    defines = {name: int(value) for name, value in re.findall(r"^#define (\w+) (\d+)\s*$", text, re.M)}
    structs = {}
    for body, name in re.findall(r"typedef struct \{(.*?)\} (\w+);", text, re.S):
        structs[name] = {field: int(size) for field, size in re.findall(r"char (\w+)\[(\d+)\];", body)}
    return defines, structs


DEFINES, STRUCTS = model_h()
SESSION, HOST, USAGE, MODEL = STRUCTS["ac_session_t"], STRUCTS["ac_host_t"], STRUCTS["ac_usage_t"], STRUCTS["ac_model_t"]

# Every *_CHARS limit in fleet.py, and the C buffers each one's text goes into. NAME_CHARS is a row's title when
# the session has none.
BUFFERS = {
    "TITLE_CHARS": [SESSION["title"]],
    "NAME_CHARS": [SESSION["title"]],
    "DETAIL_CHARS": [SESSION["detail"]],
    "TODO_CHARS": [SESSION["todo"]],
    "HOST_CHARS": [SESSION["host"], HOST["name"]],
    "TOKENS_CHARS": [SESSION["tokens"]],
    "USAGE_LABEL_CHARS": [USAGE["label"]],
}


def test_the_counts_match():
    assert fleet.MAX_SESSIONS == DEFINES["AC_MAX_SESSIONS"]
    assert fleet.MAX_USAGE == DEFINES["AC_MAX_USAGE"]


def test_every_limit_is_checked_against_a_buffer():
    limits = {name for name in vars(fleet) if name.endswith("_CHARS")}
    assert limits == set(BUFFERS)


def test_every_limit_fits_its_buffer_with_the_terminator():
    for name, sizes in BUFFERS.items():
        for size in sizes:
            assert getattr(fleet, name) + 1 <= size, f"fleet.{name} = {getattr(fleet, name)} does not fit char[{size}]"


def test_the_texts_not_cut_by_a_limit_fit_too():
    assert len(fleet.TODO_PENDING) + 1 <= SESSION["todo"]
    assert len(fleet.row_title({})) + 1 <= SESSION["title"]  # "UNTITLED"
    assert len(fleet.session_key("H" * 100, {"id": "x" * 100})) + 1 <= SESSION["key"]
    assert len(fleet.revision({"sessions": []})) + 1 <= MODEL["rev"]
    for label in fleet.USAGE_LABELS.values():
        assert len(label) <= fleet.USAGE_LABEL_CHARS


def test_the_time_zone_fits():
    """/api/fleet's "tz": the longest the hub's settings allow, whole in the model (fleet.c leaves out one that is not)."""
    longest = max(n for n in range(1, 256) if config.POSIX_TZ.match("A" * n))
    assert longest + 1 <= MODEL["tz"]


def test_the_state_names_match():
    text = (SHARED / "fleet.c").read_text()
    firmware = dict(re.findall(r'\[AC_(\w+)\]\s*=\s*"(\w+)"', text))
    states = {fleet.WORKING, fleet.WAITING, fleet.IDLE, fleet.RUNNING, fleet.DONE, fleet.FAILED, fleet.STOPPED}
    assert set(firmware.values()) == states == set(fleet.ORDER)
    enum = re.search(r"typedef enum \{(.*?)\} ac_status_t;", (SHARED / "model.h").read_text(), re.S).group(1)
    assert set(re.findall(r"AC_(\w+),", enum)) - {"STATUS_COUNT"} == set(firmware)


def test_the_pending_todo_is_the_one_the_screen_knows():
    """ui.c prints the to-do line paler once it is an answer; while it is still TODO_PENDING it stays in the row's colour."""
    ui = (SHARED / "ui.c").read_text()
    assert re.search(r'#define TODO_PENDING "(.*?)"', ui).group(1) == fleet.TODO_PENDING

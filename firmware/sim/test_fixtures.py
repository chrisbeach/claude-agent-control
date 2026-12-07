#!/usr/bin/env python3
"""Writes the fixtures test_shared.c checks fleet.c against: /api/fleet answers made by the hub's own
fleet.build (../../hub/agent_control/fleet.py), every text in them as long as the hub ever makes it, and
for each the model ac_fleet_parse must make of it, in the form test_shared.c prints a model.
    test_fixtures.py DIR    writes DIR/<name>.json and DIR/<name>.expect
Run via `make test`."""
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "hub"))
from agent_control import fleet  # noqa: E402  (fleet.py is plain Python: no packages needed)

NOW = 1795049400
LONG = "a very long line of text that runs on well past anything the display has room for " * 3
TZ = "<+0545>-05:45<+0645>-06:45,M3.5.0/+001:30:00,M10.5.0/+002:45:00"  # as long as the hub sends one: 63
USAGE_LABELS = {"seven_day": "WEEK", "seven_day_fable": "FABLE", "five_hour": "5H", "one_more": "EXTRA"}  # one past MAX_USAGE


def session(i, **raw):
    """A probe's row: a different process each, long enough a title, name and reason to be cut."""
    return {"pid": 4_000_000 + i, "startedAt": (NOW - 600 * i) * 1000, "activeAt": NOW - 60 * i, "name": f"session-{i}-" + LONG,
            "title": f"{i} " + LONG, "cost": 99_999_999_999 // (i + 1), **raw}


def max_fleet():
    """As many sessions as the display holds, in every state, with every text at the hub's limit."""
    rows = []
    for i in range(fleet.MAX_SESSIONS):
        kind = i % 8
        if kind == 0:
            rows.append(session(i, status="busy", used=True))
        elif kind == 1:
            rows.append(session(i, status="waiting", used=True, waitingFor=LONG, replyId=f"r{i}"))
        elif kind == 2:
            rows.append(session(i, status="idle", used=False, title=None))  # titled by its name
        elif kind == 3:
            rows.append({k: v for k, v in session(i).items() if k != "title"})  # a headless run: no status
        elif kind == 4:
            rows.append(session(i, status="idle", used=True, replyId=f"r{i}"))
        elif kind == 5:
            rows.append({"id": f"background-{i}-" + "x" * 40, "kind": "background", "state": "failed", "title": LONG, "replyId": f"r{i}"})
        elif kind == 6:
            rows.append({"id": f"background-{i}", "kind": "background", "state": "stopped"})
        else:
            rows.append(session(i, status="idle", used=True, replyId=f"r{i}"))
    # what is left to do: being written, cut to fit, "nothing" (the row is dimmed), or exactly the limit long
    todos = {f"r{i}": None if i % 8 == 7 else [LONG, f"nothing - {LONG}", "Y" * fleet.TODO_CHARS][i % 3] for i in range(len(rows))}
    hosts = [
        fleet.HostSnapshot("devbox-upstairs", at=NOW, sessions=rows[:10]),
        fleet.HostSnapshot("buildbox", at=NOW, sessions=rows[10:20]),
        fleet.HostSnapshot("laptop", at=NOW, sessions=rows[20:]),
        fleet.HostSnapshot("nas", at=0),  # never reported: off
    ]
    usage = {"seven_day": 33.4, "seven_day_fable": 100, "five_hour": 0, "one_more": 12}
    return fleet.build(hosts, fleet.Tracker(), usage, NOW, todos, USAGE_LABELS)


def empty_fleet():
    """A hub with nothing to show and no allowance figure."""
    return fleet.build([fleet.HostSnapshot("devbox", at=NOW)], fleet.Tracker(), None, NOW)


def answer(body, tz=None):
    """/api/fleet's answer, as hub.py serves it: with "tz" when the hub knows its time zone."""
    return {"rev": fleet.revision(body), "now": NOW, **({"tz": tz} if tz else {}), **body}


def expect(a):
    """The model fleet.c must make of answer `a`, line by line, as test_shared.c's dump() prints it."""
    lines = [f"rev={a['rev']}", f"now={a['now']}", f"tz={a.get('tz', '')}",
             f"counts={a['counts']['working']} {a['counts']['waiting']} {a['counts']['done']}"]
    lines += [f"usage.{i}={u['label']} {u['percent']}" for i, u in enumerate(a["usage"])]
    lines += [f"host.{i}={h['name']} up={int(h['up'])} sessions={h['sessions']} waiting={h['waiting']}" for i, h in enumerate(a["hosts"])]
    for i, s in enumerate(a["sessions"]):
        lines += [f"session.{i}.key={s['key']}", f"session.{i}.host={s['host']}", f"session.{i}.status={s['status']}",
                  f"session.{i}.title={s['title']}", f"session.{i}.detail={s['detail']}", f"session.{i}.todo={s['todo']}",
                  f"session.{i}.quiet={int(s['quiet'])}", f"session.{i}.since={s['since']}", f"session.{i}.tokens={s['tokens']}"]
    return "\n".join(lines) + "\n"


def main():
    out = pathlib.Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    assert len(TZ) == 63
    for name, (body, tz) in {"max": (max_fleet(), TZ), "empty": (empty_fleet(), None)}.items():
        a = answer(body, tz)
        (out / f"{name}.json").write_text(json.dumps(a, indent=1))
        (out / f"{name}.expect").write_text(expect(a))
    return 0


if __name__ == "__main__":
    sys.exit(main())

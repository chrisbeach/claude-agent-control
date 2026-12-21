"""The agent-control hub: one small service that knows every live Claude Code session
on the configured hosts and serves them to the display.

It keeps one probe (probe.py) running per host: a child process for a host whose
target is this machine, `ssh <target> python3 -` for the others. Each probe prints a
JSON line every few seconds; the hub folds the lines into the display's view
(fleet.py) and answers

    GET /api/fleet[?rev=<rev>&wait=<seconds>]   bearer = the device key; long poll
    POST /api/focus?key=<row key>               bearer = the device key; raise that session's window
    POST /api/new                               bearer = the device key; open a new session on the desktop
    GET /healthz                                 per-host probe state  } open, or bearer = the device key
    GET /metrics                                 Prometheus text       } with AGENT_CONTROL_PROTECT_STATUS=1

Run: uvicorn --factory agent_control.hub:create_app --host 0.0.0.0 --port 8767

Settings: config.py. Commands on other hosts: remote.py. Usage gauges: usage.py. /metrics: metrics.py.
"""
import asyncio
import contextlib
import hmac
import json
import logging
import pathlib
import re
import shlex
import sys
import time

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import PlainTextResponse

from . import fleet, metrics, todo
from .cli import Cli
from .config import Settings, SettingsError
from .remote import Remote, refusal
from .usage import Usage

log = logging.getLogger("agent_control")

PROBE_PATH = pathlib.Path(__file__).with_name("probe.py")
MAX_WAIT_SECONDS = 50          # under any proxy's read timeout; the display asks for 25
SWEEP_SECONDS = 2              # how often a host going quiet is noticed
RESTART_MIN_SECONDS, RESTART_MAX_SECONDS = 2, 30
PROBE_ERROR_CHARS = 200        # of the last line a probe or its ssh left on stderr, for /healthz and the log
STDERR_WAIT_SECONDS = 2        # for that line once the probe has gone: a child of its own may hold the pipe open
# The probe on another host: its plain python3, reading the script from stdin.
REMOTE_COMMAND = "exec python3 -u - --interval {interval}"
# A tap on the display raises the session's terminal window on its own desktop, by running the configured focus
# command (the host's own AGENT_CONTROL_FOCUS_COMMAND_<LABEL>, else AGENT_CONTROL_FOCUS_COMMAND) on the session's
# host with {id} (the session id), {pid} (its process), {state} (its row's state, e.g. done) and {title} (its row's
# title, shell-quoted) filled in. How a window can be raised depends on the desktop, so the hub ships no command of
# its own.
SESSION_ID = re.compile(r"\A[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
# In one pass: a title that itself reads "{id}" is not filled in again.
FOCUS_FIELDS = re.compile(r"\{(id|pid|state|title)\}")
# The display's "+" opens a new session on one desktop: launch.py, piped to that host's python like the probe,
# starts a desktop launcher (a .desktop entry whose command opens a terminal running `claude`) there.
LAUNCH_PATH = pathlib.Path(__file__).with_name("launch.py")
LAUNCH_COMMAND = "python3 - {launcher}"


class Hub:
    def __init__(self, settings):
        self.settings = settings
        self.hosts = [fleet.HostSnapshot(label, target) for label, target in settings.hosts]
        self.remote = Remote(settings.control_dir)
        self.tracker = fleet.Tracker()
        # This host's `claude -p` writes the to-do line of a stopped session and says how much of the plan is used.
        self.cli = Cli(settings.claude, settings.claude_dir) if settings.claude else None
        self.todos = todo.Todos(self.cli, self.publish) if self.cli and settings.todo_lines else None
        self.usage = Usage(self.cli) if self.cli and settings.usage_labels else None
        self.body, self.rev = None, ""
        self.changed = asyncio.Event()
        self.last_display_poll = 0.0
        self.heartbeat = 0.0        # when the sweep loop last went round
        self.task_restarts = {}      # background loop -> times it has died and been started again
        self.publish()

    # ---- state ----

    def publish(self):
        """Rebuilds the view; wakes the long polls when it changed."""
        now = time.time()
        usage = self.usage.current(now) if self.usage else None
        body = fleet.build(self.hosts, self.tracker, usage, now, self.todos, self.settings.usage_labels)
        rev = fleet.revision(body)
        if rev != self.rev:
            self.body, self.rev = body, rev
            waiting, self.changed = self.changed, asyncio.Event()
            waiting.set()

    def ingest(self, host, report):
        """One probe line for `host`. A report carrying an error leaves the host's last good time alone,
        so it ages into "off" instead of showing an empty, healthy-looking host."""
        host.error = str(report.get("error") or "")
        if not host.error:
            host.at = time.time()
            host.home = str(report.get("home") or "")
            host.sessions = [s for s in report.get("sessions") or [] if isinstance(s, dict) and not self.own_run(host, s)]
            if self.todos:
                for s in host.sessions:
                    self.todos.want(s.get("replyId"), s.get("reply"), note=todo.note_for(s))
        self.publish()

    def own_run(self, host, session):
        """A `claude -p` the hub itself started: not something to show."""
        return bool(self.cli) and host.is_local and self.cli.mine(session.get("pid"))

    # ---- probes ----

    async def _spawn(self, host):
        if host.is_local:
            return await asyncio.create_subprocess_exec(
                sys.executable, "-u", str(PROBE_PATH), "--interval", str(self.settings.interval),
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        with PROBE_PATH.open("rb") as script:  # ssh hands the file to the far python as its program
            return await asyncio.create_subprocess_exec(
                *self.remote.ssh(host.target, REMOTE_COMMAND.format(interval=self.settings.interval), master=True),
                stdin=script, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)

    @staticmethod
    async def _last_words(stream):
        """Reads what a probe (or its ssh) says on stderr to its end, so that it never blocks; the last line of it."""
        last = b""
        while chunk := await stream.read(4096):  # not by lines: one longer than the reader's limit would raise
            last = (last + chunk)[-4096:]
        lines = [line.strip() for line in last.decode(errors="replace").splitlines() if line.strip()]
        return lines[-1][:PROBE_ERROR_CHARS] if lines else ""

    async def watch(self, host):
        delay = RESTART_MIN_SECONDS
        while True:
            proc = words = None
            try:
                proc = await self._spawn(host)
                words = asyncio.create_task(self._last_words(proc.stderr))
                async for line in proc.stdout:
                    try:
                        report = json.loads(line)
                    except ValueError:
                        continue  # a login banner or the like
                    if isinstance(report, dict):
                        self.ingest(host, report)
                        delay = RESTART_MIN_SECONDS
                status, said = await proc.wait(), await asyncio.wait_for(words, STDERR_WAIT_SECONDS)
                host.error = f"probe exited ({status})" + (f": {said}" if said else "")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                host.error = f"probe failed: {exc}"
            finally:
                if words:
                    words.cancel()
                if proc and proc.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
            log.warning("%s: %s; retrying in %d s", host.name, host.error, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, RESTART_MAX_SECONDS)

    async def sweep(self):
        while True:
            await asyncio.sleep(SWEEP_SECONDS)
            self.publish()
            self.heartbeat = time.time()

    # ---- the background work as a whole ----

    def jobs(self):
        """The loops that must run for as long as the hub does, by name."""
        jobs = {f"probe:{h.name}": (lambda h=h: self.watch(h)) for h in self.hosts}
        jobs["sweep"] = self.sweep
        if self.usage:
            jobs["usage"] = lambda: self.usage.poll(self.publish)
        return jobs

    async def keep(self, name, job):
        """Runs one background loop for ever. None of them is meant to return or raise; one that does is
        logged, counted (agent_control_task_restarts_total, which the alert watches) and started again."""
        while True:
            try:
                await job()
                log.error("%s returned; starting it again", name)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("%s died; starting it again", name)
            self.task_restarts[name] += 1
            await asyncio.sleep(RESTART_MIN_SECONDS)

    def start(self):
        jobs = self.jobs()
        self.task_restarts = dict.fromkeys(jobs, 0)  # exported at 0 from the start, so the first restart shows as an increase
        return [asyncio.create_task(self.keep(name, job)) for name, job in jobs.items()]

    # ---- answers ----

    async def fleet_answer(self, rev, wait):
        if rev and rev == self.rev and wait > 0:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.changed.wait(), min(wait, MAX_WAIT_SECONDS))
        self.last_display_poll = time.time()
        tz = {"tz": self.settings.timezone} if self.settings.timezone else {}  # for the display's clock
        return {"rev": self.rev, "now": int(time.time()), **tz, **self.body}

    async def focus(self, key):
        """Raises the window of the session shown under `key`, on the host it runs on. Always an answer the
        display can print: {"ok": bool, "message": capitals}."""
        now = time.time()
        found = next(((h, s) for h in self.hosts if h.up(now) for s in h.sessions if fleet.session_key(h.name, s) == key), None)
        if found is None:
            return {"ok": False, "message": "THAT SESSION HAS ENDED"}
        host, raw = found
        where = fleet.display_text(host.name, fleet.HOST_CHARS)
        template = self.settings.focus_command_for(host.name)
        if not template:
            own = host.name in self.settings.focus_commands  # switched off for this host alone
            return {"ok": False, "message": f"WINDOW SWITCHING IS NOT SET UP FOR {where}" if own else "WINDOW SWITCHING IS NOT SET UP ON THE HUB"}
        session_id = str(raw.get("sessionId") or "").lower()
        pid = raw.get("pid")
        if not SESSION_ID.match(session_id) or not (isinstance(pid, int) and pid > 0):  # both go into a shell command
            return {"ok": False, "message": "THAT SESSION HAS NO ID TO SWITCH TO"}
        state = self.tracker.status(key, raw)
        if state is None:  # not shown on the display, so not a row anyone tapped
            return {"ok": False, "message": "THAT SESSION HAS ENDED"}
        fields = {"id": session_id, "pid": str(pid), "state": state, "title": shlex.quote(fleet.row_title(raw))}
        command = FOCUS_FIELDS.sub(lambda m: fields[m.group(1)], template)  # not format(): shells use braces
        status, err = await self.remote.run(host.target, command)
        if status == 0:
            return {"ok": True, "message": f"WINDOW RAISED ON {where}"}
        if status == 127:
            return {"ok": False, "message": f"THE FOCUS COMMAND IS NOT INSTALLED ON {where}"}
        message = refusal(host.name, host.target, status, err, f"COULD NOT RAISE THE WINDOW ON {where}")
        log.info("focus %s: exit %s: %s", key, status, message)
        return {"ok": False, "message": message}

    async def new_session(self):
        """Opens a new Claude Code session on the desktop AGENT_CONTROL_NEW_SESSION_HOST names (the display's "+").
        Answers as focus does."""
        if not self.settings.new_session_host:
            return {"ok": False, "message": "NO DESKTOP IS SET UP FOR NEW SESSIONS"}
        (label, target), launcher = self.settings.new_session_host, self.settings.new_session_launcher
        where = fleet.display_text(label, fleet.HOST_CHARS)
        with LAUNCH_PATH.open("rb") as script:  # the far python reads its program from stdin
            status, err = await self.remote.run(target, LAUNCH_COMMAND.format(launcher=launcher), stdin=script)
        if status == 0:
            log.info("new session opened on %s", label)
            return {"ok": True, "message": f"NEW SESSION OPENED ON {where}"}
        message = refusal(label, target, status, err, f"COULD NOT OPEN A SESSION ON {where}")
        log.info("new session on %s: exit %s: %s", label, status, message)
        return {"ok": False, "message": message}

    def health(self):
        now = time.time()
        return {"ok": True, "rev": self.rev, "hosts": {
            h.name: {"up": h.up(now), "age_seconds": round(now - h.at, 1) if h.at else None, "sessions": len(h.sessions), "error": h.error}
            for h in self.hosts}}

def create_app(hub=None):
    """`hub` is for tests; left out, the hub is built from the environment (here, so that a bad setting stops
    uvicorn before it listens) and its probes are started."""
    owned = hub is None
    if owned:
        try:
            settings = Settings.from_env()
        except SettingsError as exc:
            log.error("agent-control cannot start: %s", exc)
            raise SystemExit(2) from None

    @contextlib.asynccontextmanager
    async def lifespan(app):
        nonlocal hub
        tasks = []
        if owned:
            hub = Hub(settings)
            tasks = hub.start()
            log.info("watching %s", ", ".join(f"{h.name} ({h.target})" for h in hub.hosts))
        app.state.hub = hub
        yield
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    app = FastAPI(title="agent-control", lifespan=lifespan)

    def device(authorization):
        hub_ = app.state.hub
        if not hmac.compare_digest(authorization.encode(), f"Bearer {hub_.settings.device_key}".encode()):
            raise HTTPException(401, "bad or missing bearer token")
        return hub_

    def status_reader(authorization):
        """The hub, for /healthz and /metrics: open to anyone (a Prometheus scrape) unless the settings protect them."""
        return device(authorization) if app.state.hub.settings.protect_status else app.state.hub

    @app.get("/api/fleet")
    async def api_fleet(rev: str = "", wait: float = 0, authorization: str = Header("")):
        return await device(authorization).fleet_answer(rev, wait)

    @app.post("/api/focus")
    async def api_focus(key: str, authorization: str = Header("")):
        return await device(authorization).focus(key)

    @app.post("/api/new")
    async def api_new(authorization: str = Header("")):
        return await device(authorization).new_session()

    @app.get("/healthz")
    async def healthz(authorization: str = Header("")):
        return status_reader(authorization).health()

    @app.get("/metrics", response_class=PlainTextResponse)
    async def metrics_page(authorization: str = Header("")):
        return metrics.render(status_reader(authorization))

    return app

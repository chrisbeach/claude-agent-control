"""The hub's /metrics page: Prometheus text about the hub's own health and the sessions it sees."""
import time

from . import fleet


def header(name, help_text, kind="gauge"):
    """The HELP and TYPE lines that head a metric."""
    return [f"# HELP {name} {help_text}", f"# TYPE {name} {kind}"]


def render(hub, now=None):
    now = time.time() if now is None else now
    # The probed machine is `probed_host`: Prometheus gives every series of a job the `host` it was scraped from.
    lines = header("agent_control_heartbeat_timestamp_seconds", "When the hub last went round its sweep loop.")
    lines += [f"agent_control_heartbeat_timestamp_seconds {hub.heartbeat:.0f}"]
    lines += header("agent_control_task_restarts_total", "Times a background loop has died and been started again.", "counter")
    lines += [f'agent_control_task_restarts_total{{task="{name}"}} {count}' for name, count in hub.task_restarts.items()]
    lines += header("agent_control_host_up", "1 while the host's probe is reporting.")
    lines += [f'agent_control_host_up{{probed_host="{h.name}"}} {int(h.up(now))}' for h in hub.hosts]
    lines += header("agent_control_probe_last_report_timestamp_seconds", "When the host's probe last reported (0: never).")
    lines += [f'agent_control_probe_last_report_timestamp_seconds{{probed_host="{h.name}"}} {h.at:.0f}' for h in hub.hosts]
    lines += header("agent_control_sessions", "Live Claude Code sessions by host and state.")
    for h in hub.hosts:
        states = [hub.tracker.status(fleet.session_key(h.name, s), s) for s in h.sessions] if h.up(now) else []
        lines += [f'agent_control_sessions{{probed_host="{h.name}",state="{state}"}} {states.count(state)}' for state in fleet.ORDER]
    if hub.usage:
        lines += header("agent_control_usage_last_fetch_timestamp_seconds", "When Prometheus last answered the allowance query (0: never).")
        lines += [f"agent_control_usage_last_fetch_timestamp_seconds {hub.usage.fetched_at:.0f}"]
    lines += header("agent_control_display_last_poll_timestamp_seconds", "When the display last asked for the fleet (0: never).")
    lines += [f"agent_control_display_last_poll_timestamp_seconds {hub.last_display_poll:.0f}"]
    if hub.todos:
        lines += header("agent_control_todo_calls_total", "claude -p runs made to write a stopped session's to-do line.", "counter")
        lines += [f"agent_control_todo_calls_total {hub.todos.calls}"]
        lines += header("agent_control_todo_failures_total", "Of those, runs that gave no line.", "counter")
        lines += [f"agent_control_todo_failures_total {hub.todos.failures}"]
    return "\n".join(lines) + "\n"

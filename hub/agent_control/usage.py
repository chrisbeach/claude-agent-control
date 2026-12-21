"""How much of the Claude plan is used, for the display's ring gauges: what `claude -p /usage` prints on this machine.

    Current session: 7% used · resets 3pm (Europe/London)
    Current week (all models): 14% used · day 3 of 7 · resets Dec 26, 4pm (Europe/London)
    Current week (Fable): 13% used · resets Dec 26, 4pm (Europe/London)

Claude Code answers that itself, so it costs no tokens. A login without a plan (an API key) has no such lines.
"""
import asyncio
import logging
import re
import time

log = logging.getLogger("agent_control")

POLL_SECONDS = 300
MAX_AGE_SECONDS = 1800   # figures older than this are not shown
LINE = re.compile(r"^\s*Current (?:session|week \((?P<model>[^)]+)\)): (?P<percent>\d+(?:\.\d+)?)% used", re.MULTILINE)


def windows(text):
    """{window: percent} from what /usage prints: five_hour, seven_day (all models) and seven_day_<model>."""
    found = {}
    for line in LINE.finditer(text):
        model = re.sub(r" only$", "", (line["model"] or "").lower())
        window = "five_hour" if not model else "seven_day" if model == "all models" else "seven_day_" + re.sub(r"\W+", "_", model)
        found[window] = float(line["percent"])
    return found


class Usage:
    def __init__(self, cli):
        self.cli = cli
        self.values, self.at = None, 0.0   # {window: percent}, and when Claude Code last gave them (0: never)
        self.problem = ""

    def current(self, now):
        """{window: percent}, or None when there are no figures or they are too old to show."""
        return self.values if self.values and now - self.at <= MAX_AGE_SECONDS else None

    async def fetch(self):
        """Asks once. A try that fails leaves the last figures to age out on their own, and is logged once."""
        try:
            values = windows(await self.cli.ask("/usage"))
            if not values:
                raise RuntimeError("claude -p /usage gave no plan figures (logged out, or an API key in place of a plan?)")
            self.values, self.at, self.problem = values, time.time(), ""
        except Exception as exc:
            if str(exc) != self.problem:
                log.warning("usage gauges: %s", exc)
            self.problem = str(exc)

    async def poll(self, on_change):
        """Asks every POLL_SECONDS for ever, calling `on_change` after each try."""
        while True:
            await self.fetch()
            on_change()
            await asyncio.sleep(POLL_SECONDS)

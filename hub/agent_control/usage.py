"""The plan's allowance, from an exporter's series in Prometheus (see the README): the display's ring gauges."""
import asyncio
import json
import logging
import time
import urllib.parse
import urllib.request

log = logging.getLogger("agent_control")

POLL_SECONDS = 60
MAX_AGE_SECONDS = 1800   # the exporter refreshes every 5 min; older than this is not shown


class Usage:
    def __init__(self, prometheus):
        self.prometheus = prometheus.rstrip("/")
        self.values, self.at = None, 0.0   # {window: percent}, and when the exporter fetched them
        self.fetched_at = 0.0              # when Prometheus last answered the query

    def current(self, now):
        """{window: percent}, or None when there are no figures or they are too old to show."""
        return self.values if self.values and now - self.at <= MAX_AGE_SECONDS else None

    def _query(self, expr):
        url = f"{self.prometheus}/api/v1/query?" + urllib.parse.urlencode({"query": expr})
        with urllib.request.urlopen(url, timeout=6) as response:
            return json.load(response)["data"]["result"]

    def _fetch(self):
        fetched = [float(r["value"][1]) for r in self._query("max(claude_usage_last_fetch_timestamp_seconds)")]
        windows = {r["metric"].get("window", ""): float(r["value"][1])
                   for r in self._query("max by (window) (claude_allowance_used_percent)")}
        return windows, (fetched[0] if fetched else 0.0)

    async def poll(self, on_change):
        """Asks Prometheus every POLL_SECONDS for ever, calling `on_change` after each try."""
        while True:
            try:
                self.values, self.at = await asyncio.to_thread(self._fetch)
                self.fetched_at = time.time()
            except Exception as exc:  # the figures age out on their own
                log.warning("usage: %s", exc)
            on_change()
            await asyncio.sleep(POLL_SECONDS)

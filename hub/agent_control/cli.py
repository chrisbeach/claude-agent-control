"""The hub's own runs of this machine's `claude -p`: for the to-do lines (todo.py) and the plan's usage (usage.py).

Such a run is itself a live session as far as `claude agents --json` is concerned; the pids of these runs are kept in
`own_pids` (and for a little while after they end, as a probe line can be a few seconds old) so the hub can leave them
off the display.
"""
import asyncio
import contextlib
import os
import pathlib
import time

from .probe import claude_env

TIMEOUT_SECONDS = 60
OWN_PID_GRACE_SECONDS = 20


class Cli:
    def __init__(self, claude, workdir):
        self.claude = os.path.expanduser(claude)
        self.workdir = pathlib.Path(os.path.expanduser(workdir))
        self.own_pids = {}              # pid of a claude -p run -> when it ended (0 while it runs)

    def mine(self, pid):
        ended = self.own_pids.get(pid)
        return ended is not None and (ended == 0 or time.time() - ended < OWN_PID_GRACE_SECONDS)

    async def ask(self, prompt, *options):
        """What `claude -p` prints for `prompt`. The run loads no MCP servers and leaves no session behind."""
        self.workdir.mkdir(parents=True, exist_ok=True)  # an empty project: no CLAUDE.md, no memory
        proc = await asyncio.create_subprocess_exec(
            self.claude, "-p", *options, "--no-session-persistence", "--strict-mcp-config",
            cwd=str(self.workdir), env={**claude_env(self.claude), "MAX_THINKING_TOKENS": "0"},
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        self.own_pids[proc.pid] = 0
        try:
            out, err = await asyncio.wait_for(proc.communicate(prompt.encode()), TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            raise RuntimeError(f"claude -p gave no answer in {TIMEOUT_SECONDS} s")
        finally:
            if proc.returncode is None:  # too slow, or the hub is stopping
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
            self.own_pids[proc.pid] = time.time()
            self._forget_old_pids()
        if proc.returncode != 0:
            raise RuntimeError(f"claude -p exited {proc.returncode}: {err.decode(errors='replace').strip()[:200]}")
        return out.decode(errors="replace")

    def _forget_old_pids(self):
        now = time.time()
        for pid in [p for p, ended in self.own_pids.items() if ended and now - ended > OWN_PID_GRACE_SECONDS]:
            del self.own_pids[pid]

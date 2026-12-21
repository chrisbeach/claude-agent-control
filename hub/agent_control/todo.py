"""The line of what is left for the person to do, for each session that has stopped.

The probe sends a stopped session's last turn (`reply`, keyed by `replyId`, the id of
its last message). Each new turn is put once to a small, fast model through the
host's own `claude -p` (the Claude plan, no API key), which answers in one short
line: "Approve git push to master", "Pick mockup A, B or C", "Nothing - straps
rebuilt". The answer is kept per replyId, so a turn costs one call however long
the session then sits there.
"""
import asyncio
import logging
import time
from collections import OrderedDict

log = logging.getLogger("agent_control")

PENDING = None           # asked, no answer yet
KEEP_TURNS = 256         # answers remembered; a turn that has dropped out is asked again if it is still shown
CONCURRENCY = 2
# A turn that got no answer (claude logged out, the plan's limit reached, no network) is asked about again while it is
# still shown: this long after the first failure, then twice as long each time.
RETRY_FIRST_SECONDS, RETRY_LONGEST_SECONDS = 60, 3600
MODEL = "haiku"
SYSTEM_PROMPT = (
    "You read the last turn of a Claude Code session and tell its user, in ONE line of at most 50 characters (a display shows it; shorter is better), "
    "what is outstanding for THEM to do now: an action, a decision, a question to answer, something to approve, "
    "run, check or test. Start with a verb (e.g. \"Approve git push to master\", \"Pick mockup A, B or C\", "
    "\"Run the migration on staging\", \"Try the new login page\"). If nothing is asked of the user, write "
    "\"Nothing - \" and the outcome in a few words. Reply with that line only: no quotes, no markdown."
)
WAITING_NOTE = ("The session is now stopped WAITING for the user: a permission prompt for its last tool call, "
                "or a question it asked. Say what they must answer or approve.")
INTERRUPTED_NOTE = ("The user INTERRUPTED this turn before it finished (or turned down the tool call it was about to make), "
                    "and the session is now stopped waiting for their further instructions. So something IS asked of them: "
                    "never answer \"Nothing\". Say what they need to tell it, e.g. \"Say whether to rerun the migration\" "
                    "or \"Give new instructions for the login page\".")

# Only for a session in another script: in the system prompt, for every session, a line on the language changed
# haiku's judgement of what is outstanding (tried on real turns: "Approve ..." for a turn that asked nothing).
ENGLISH_NOTE = "Write the line in English: the display has no letters but A to Z."
OTHER_SCRIPT_SHARE = 0.2


def in_another_script(text):
    """Whether a good part of the text's letters are ones the display cannot draw (Cyrillic, Chinese, Greek ...)."""
    letters = [c for c in text if c.isalpha()]
    return sum(c > "\u024f" for c in letters) > OTHER_SCRIPT_SHARE * len(letters)


def note_for(session):
    """What to tell the model about how a probe's session stopped, if anything."""
    if session.get("interrupted"):
        return INTERRUPTED_NOTE
    return WAITING_NOTE if session.get("status") == "waiting" else ""


class Todos:
    def __init__(self, cli, on_change, model=MODEL):
        self.cli = cli
        self.on_change = on_change
        self.model = model
        self.answers = OrderedDict()    # replyId -> line, "" (no answer yet: see self.failed) or PENDING
        self.failed = {}                # replyId -> (failures in a row, when to ask again)
        self.calls = 0
        self.failures = 0
        self._slots = asyncio.Semaphore(CONCURRENCY)

    def get(self, reply_id, default=""):
        return self.answers.get(reply_id, default)

    def want(self, reply_id, reply, note=""):
        """Asks about a turn not yet asked about (`note`, WAITING_NOTE or INTERRUPTED_NOTE, says how it ended). Returns at once; on_change runs when the answer is in."""
        if not reply_id or not reply:
            return
        if reply_id in self.answers:
            self.answers.move_to_end(reply_id)
            if reply_id not in self.failed or time.time() < self.failed[reply_id][1]:
                return
        else:
            self.answers[reply_id] = PENDING  # a turn asked about again keeps its empty line meanwhile
        while len(self.answers) > KEEP_TURNS:
            self.failed.pop(self.answers.popitem(last=False)[0], None)
        if reply_id in self.failed:
            self.failed[reply_id] = (self.failed[reply_id][0], float("inf"))  # under way: not asked twice at once
        asyncio.get_running_loop().create_task(self._ask(reply_id, reply, note))

    async def _ask(self, reply_id, reply, note):
        notes = [note, ENGLISH_NOTE if in_another_script(reply) else ""]
        prompt = "\n\n".join([n for n in notes if n] + ["The session's last turn:", reply])
        try:
            async with self._slots:
                line = await self.ask(prompt)
        except Exception as exc:
            self.failures += 1
            log.warning("to-do line for %s: %s", reply_id, exc)
            line = ""
        if reply_id in self.answers:
            self.answers[reply_id] = line
            if line:
                self.failed.pop(reply_id, None)
            else:
                times = self.failed.get(reply_id, (0, 0))[0] + 1
                self.failed[reply_id] = (times, time.time() + min(RETRY_FIRST_SECONDS * 2 ** (times - 1), RETRY_LONGEST_SECONDS))
        self.on_change()

    async def ask(self, prompt):
        """One claude -p run: the first line of its answer."""
        self.calls += 1
        out = await self.cli.ask(prompt, "--model", self.model, "--tools", "", "--system-prompt", SYSTEM_PROMPT)
        lines = [l.strip().strip('"') for l in out.splitlines() if l.strip()]
        if not lines:
            raise RuntimeError("claude -p answered nothing")
        return lines[0]

"""Sessions waiting on her, as the ear knows them: which ones she has heard,
when to chime about the rest, and the words that read them out.

The server keeps the list (notices.py at the repo root, door
/api/ear/notices); the ear asks for it every half minute (ear.py,
Ear.poll_notices). This file is the part with no sound and no network, so
the tests can drive it with a clock of their own:

  ASKS            the phrase that asks for them in so many words ("any
                  notices", "what's waiting", "who needs me") — the whole
                  utterance only, like modes.BACK_TO_JOURNAL
  words(list)     the sentence that reads them: "Two sessions want you.
                  Ear alerts has questions for you. Lights fix needs your
                  sudo password." Sessions by title, never by id; at most
                  READ_AT_MOST, then "and N more"
  Bell            the heard set (kept in notices_heard.json, so a restart
                  doesn't chime about what she already heard; the very first
                  list counts as heard, so the ear starts quiet), the chime
                  every CHIME_EVERY seconds while anything it may sound for
                  is unheard, and whether a read-out is owed: a chime went
                  unanswered and she has spoken since
  sounds_for(n)   which notices may make a sound at all: only Coding-room
                  ones, and only during Spark's hour (ear.py decides the
                  hour and the Silence switch). Every other notice is silent:
                  it pops the window, and "any notices?" reads them all.

Pure Python, safe on 3.9. tests/test_ear.py covers it.

Prompt that produced this (technical part): "some kind of notification or
chime if youre not responding immediately, that goes off every 5 minutes or
so, and i can say some kind of command or when i talk next it tells me of my
notifications".
"""
from __future__ import annotations

import json
import pathlib
import re

CHIME_EVERY = 300.0       # seconds between chimes while something is unheard
READ_AT_MOST = 5          # sessions read out by name; the rest are counted

# What each kind of notice says about its session, in words.
KIND_WORDS = {
    "questions": "has questions for you",
    "plan": "has a plan waiting for your Go",
    "sudo": "needs your sudo password",
    "file": "wants you to edit a file",
    "approval": "is waiting for you to approve a command",
}

# "Any notices?", "what's waiting", "read my notices", "who needs me",
# "notifications", "do I have any notifications", "what's waiting for me".
# Only the whole utterance: "any notices about the move…" is a journal thought.
ASKS = re.compile(
    r"^\s*(?:(?:ok(?:ay)?|hey|so|um+|uh+)[\s,]+)?(?:please[\s,]+)?(?:"
    r"(?:(?:are\s+there|do\s+i\s+have|have\s+i\s+got|any)\s+)?(?:any\s+)?(?:notices|notifications|alerts)"
    r"|(?:read|tell\s+me|give\s+me|what\s+are)\s+(?:me\s+)?(?:my\s+|the\s+)?(?:notices|notifications|alerts)"
    r"|what'?s\s+waiting(?:\s+(?:for|on)\s+me)?"
    r"|what\s+is\s+waiting(?:\s+(?:for|on)\s+me)?"
    r"|who\s+(?:needs|wants)\s+me"
    r")(?:[\s,]+please)?[\s,.!?]*$",
    re.IGNORECASE)

_NUMBERS = ("No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten")


# The room whose notices may sound during Spark's hour. Prompt: "maybe just
# when spark is activated, the spark ones can be notified within the hour
# time frame and persist for that time".
SOUNDING_ROOM = "coding"


def sounds_for(notice: dict) -> bool:
    return notice.get("room") == SOUNDING_ROOM


def asks_for_notices(text: str) -> bool:
    return bool(ASKS.match(text or ""))


def _count(n: int) -> str:
    return _NUMBERS[n] if n < len(_NUMBERS) else str(n)


def _clean_title(title: str) -> str:
    # "spin: ear-agent-alerts" reads aloud as "ear agent alerts".
    title = re.sub(r"^\s*spin:\s*", "", str(title or ""))
    return " ".join(title.replace("-", " ").replace("_", " ").split()) or "A session"


def words(notices: list) -> str:
    """The read-out: one sentence a session, the kinds it is waiting for
    joined, the longest-waiting first."""
    if not notices:
        return "Nothing is waiting."
    by_session: dict = {}
    for notice in notices:
        conv = notice.get("conv") or notice.get("title")
        entry = by_session.setdefault(conv, {"title": notice.get("title") or "", "kinds": []})
        kind = KIND_WORDS.get(notice.get("kind"), "is waiting for you")
        if kind not in entry["kinds"]:
            entry["kinds"].append(kind)
    sessions = list(by_session.values())
    n = len(sessions)
    lines = ["One session wants you." if n == 1 else f"{_count(n)} sessions want you."]
    for session in sessions[:READ_AT_MOST]:
        lines.append(f"{_clean_title(session['title'])} {' and '.join(session['kinds'])}.")
    if n > READ_AT_MOST:
        lines.append(f"And {_count(n - READ_AT_MOST).lower()} more.")
    return " ".join(lines)


class Bell:
    """What she has heard, and when to tell her about the rest.

    `heard` is a set of notice keys (each key changes when something new is
    asked, so a fresh set of questions from the same session is unheard
    again). It is kept on disk, trimmed to the keys still waiting each time
    a list arrives."""

    def __init__(self, path: pathlib.Path | None = None, every: float = CHIME_EVERY):
        self.path = path
        self.every = every
        self.heard: set = set()
        self.last_chime = None        # clock time of the last chime, None until one plays
        self.unanswered = False       # a chime played and nothing has been read since
        self.spoke_since = False      # she has spoken since that chime
        self.current: list = []
        # No heard file yet: this is the ear's first list, and everything in
        # it counts as heard. Prompt: "start quiet".
        self._first = path is not None and not path.exists()
        if path is not None:
            try:
                self.heard = set(json.loads(path.read_text()))
            except (OSError, ValueError, TypeError):
                self.heard = set()

    def update(self, notices: list) -> list:
        """Take the newest list from the server. Returns the notices new
        since the last list (unheard and not in it), which is what pops the
        window."""
        before = {n.get("key") for n in self.current}
        self.current = list(notices or [])
        keys = {n.get("key") for n in self.current}
        if self._first:
            self._first = False
            self.heard = set(keys)
            self._save()
            return []
        if self.heard - keys:
            self.heard &= keys
            self._save()
        if not self.unheard():
            self.unanswered = False
            self.last_chime = None
        return [n for n in self.current if n.get("key") not in before and n.get("key") not in self.heard]

    def unheard(self, only=None) -> list:
        """What she hasn't heard; with `only`, just the notices it passes."""
        return [n for n in self.current if n.get("key") not in self.heard and (only is None or only(n))]

    def marked(self) -> list:
        """The list with each notice marked `heard`, for the page."""
        return [dict(n, heard=n.get("key") in self.heard) for n in self.current]

    def mark_heard(self, keys=None):
        """She has heard these (all of them when None): read out, or clicked."""
        self.heard |= {n.get("key") for n in self.current} if keys is None else set(keys)
        self.unanswered = False
        self.spoke_since = False
        self._save()

    def she_spoke(self):
        if self.unanswered:
            self.spoke_since = True

    def chime_due(self, now: float, only=None) -> bool:
        """A chime is due: something (that `only` passes) is unheard, and
        none has played in the last `every` seconds (the first plays as soon
        as there is one)."""
        if not self.unheard(only):
            return False
        return self.last_chime is None or now - self.last_chime >= self.every

    def chimed(self, now: float):
        self.last_chime = now
        self.unanswered = True

    def read_due(self, only=None) -> bool:
        """A chime went unanswered and she has spoken since: read them the
        next time the ear is back to listening."""
        return self.unanswered and self.spoke_since and bool(self.unheard(only))

    def _save(self):
        if self.path is None:
            return
        try:
            self.path.write_text(json.dumps(sorted(k for k in self.heard if k)))
        except OSError as exc:
            print(f"notices: couldn't keep what was heard ({exc})", flush=True)

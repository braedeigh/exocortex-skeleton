"""Tell "pull up my coding sessions" apart from a journal thought.

When she asks the ear to show her something, the ear sends her words to the
server's show door (routes/ear.py, ear_show.py decides which page) and opens
that page in her browser. This module only decides whether an utterance IS
such a request. Pure text, no audio; tests/test_ear_pull_up.py covers it.

It counts only as the WHOLE utterance, in one of two shapes:
  - a showing verb at the start (pull up, bring up, show me, open (up), put
    up, display), with a thing to show soon after it: session(s), project(s),
    chat(s), terrain. "Pull up all of my coding sessions so that I can review
    them all."
  - the plain question "what (or which) projects are being worked on".
An optional lead-in ("okay", "so", "can you", "please") is allowed. Anything
else stays a journal thought: "open up about my feelings", "show me how to
let go", "I want to pull up my socks", "a session with my therapist went
well". "Open up about…" and "open up to…" are never a request, even with
"session" in them, because that is how a thought about opening up begins.

Prompt that produced it: "pull up the coding session for whatever project
I'm on, or like pull up all of my coding sessions so that I can review them
all, or like what projects are being currently worked on".
"""
from __future__ import annotations

import re

# A request is short: a thought that merely opens with "show me" runs on.
MOST_WORDS = 25
# How many words may sit between the verb and the thing to show.
GAP_WORDS = 8

_LEAD = r"^\s*(?:(?:ok(?:ay)?|so|um+|uh+|alright|hey)[\s,]+)?(?:(?:can|could|would)\s+you\s+)?(?:please[\s,]+)?"
_THING = r"(?:sessions?|projects?|chats?|terrain)"

SHOW_PHRASE = re.compile(
    _LEAD + r"(?:pull\s+up|bring\s+up|show\s+me|open(?!\s+up\s+(?:about|to|with)\b)(?:\s+up)?|put\s+up|display)\b"
    r"(?:[\s,]+[\w'-]+){0," + str(GAP_WORDS) + r"}?[\s,]+" + _THING + r"\b.*$",
    re.IGNORECASE)

WORKED_ON = re.compile(
    _LEAD + r"(?:what|which)\s+projects\s+are\s+(?:currently\s+)?being\s+(?:currently\s+)?worked\s+on"
    r"(?:\s+(?:right\s+now|now|currently|today|this\s+week))?[\s,.!?]*$",
    re.IGNORECASE)


def asks_to_show(text: str) -> bool:
    """Whether the whole of `text` asks to see sessions or projects."""
    text = (text or "").strip()
    if not text or len(text.split()) > MOST_WORDS:
        return False
    return bool(SHOW_PHRASE.match(text) or WORKED_ON.match(text))

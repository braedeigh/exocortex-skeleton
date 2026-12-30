"""The conversations the ear can switch into — talking to someone other
than the journal, for a while — as one small table.

The ear's usual job is journaling: what she says gathers into an entry for
the Keeper. A mode is a different listener she wakes by name: "hi house"
opens a conversation with the house fairy (the home's lights). Each mode is
one Mode entry below, saying

  kind            what the ear sends to the server as the entry's kind
                  (routes/ear.py routes on it)
  label           its name on the page ("House")
  name            its name in the ear's own sentences ("the house", "Spark")
  wake            the phrase that opens it, as Whisper or Parakeet spell it
  follow_up       seconds the ear keeps listening for this mode after a reply
                  finishes playing, with no wake phrase needed
  exits           phrases that end the conversation early ("thanks house")
  light           the light state while the ear is in the mode
  speaker         whose voice answers (voice/serve.py's voice name)
  stays           whether the whole window is the mode's (Spark): what she
                  says while its reply is still coming is for it too, and
                  waking it then saying nothing doesn't end it. A brief mode
                  (House) hands that time back to the journal.
  send_on_silence whether an entry left in silence past the draft timeout is
                  still sent, marked as closed by silence (Spark), or kept
                  only in the local log (House: lights shouldn't change unasked)
  wait            seconds to wait for its reply before saying it is late
  quiet_send      seconds of quiet after which what she said while its reply
                  was coming is sent without "send it", and a reply that came
                  while she talked is read out (Spark: 5). 0 = off (House).

How a conversation goes (ear.py does it): the wake phrase opens an entry;
words gather in it, exactly as a journal entry gathers, until a close phrase
("send it"); the whole entry is sent; when the reply has finished playing,
the ear listens `follow_up` seconds for more. Talking then opens a new entry
for the same mode; quiet that long, or an exit phrase, and the ear is back
to journaling. For House, what she says between "send it" and the end of
the reply is a journal thought, and an entry left silent past the draft
timeout is NOT sent. Spark `stays`: that time is Spark's too, and a silent
entry still goes, marked as such. "Back to journal" (BACK_TO_JOURNAL) ends
any mode.

Two rows today: HOUSE (the home fairy, brief) and SPARK (her build partner,
spark_session.py, for about an hour). Pure text, no audio: tests/test_ear.py
covers it.

Prompts that produced this (technical part): "a home bot that activates on
the ear when I say "hi house" or "hello house" and that activates a switch
to a persistent agent fairy"; then, for coding: "it switches to the coding
section for like an hour until I say to switch back to journaling".
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Pattern, Tuple


@dataclass(frozen=True)
class Mode:
    kind: str
    label: str
    wake: Pattern
    follow_up: float
    exits: Pattern
    light: str
    speaker: str
    name: str = ""
    stays: bool = False
    send_on_silence: bool = False
    wait: float = 150.0
    quiet_send: float = 0.0


# The house: "hi house", "hello, house.", "hiya house", "okay house", and
# "haus" where the transcriber writes the word that way. Parakeet often hears
# "hi" as "high" ("High house."), so that spelling counts too. "Hi, how's
# it going" must stay a journal thought: "how's" is not one of the spellings,
# and the name has to end the word.
HOUSE = Mode(
    kind="house",
    label="House",
    wake=re.compile(
        r"^\s*(?:hi|high|hai|hello|hey|hiya|okay|ok)[\s,]+(?:the\s+)?(?:house|haus|hause|houses)\b[\s,.!?:;-]*",
        re.IGNORECASE),
    follow_up=20.0,
    exits=re.compile(
        r"^\s*(?:ok(?:ay)?[\s,]+)?(?:thanks|thank\s+you|bye|goodbye|good\s*night|cheers|that'?s\s+all)"
        r"[\s,]+(?:the\s+)?(?:house|haus)\b[\s,.!?]*$",
        re.IGNORECASE),
    light="house",
    speaker="house",
    name="the house",
)

# Spark: "hey Spark", "hi spark", "hay spark", "okay sparky". Not "a spark":
# "a spark of an idea" is a journal thought. The hour starts again after
# every reply (follow_up), so an hour of quiet ends it. "Back to
# journaling" (BACK_TO_JOURNAL, below) or "thanks Spark" end it at once.
# Talking over Spark while it thinks is fine: its reply waits until she has
# been quiet for five seconds (quiet_send), then her new words go and the
# reply is read. Prompt: "if i'm talking while spark is thinking, it lets me
# keep talking and doesn't start speaking its own message unless i stop
# talking for 5 seconds, at which point it sends the message to the chat and
# reads me the message".
SPARK = Mode(
    kind="spark",
    label="Spark",
    wake=re.compile(
        r"^\s*(?:hey|hi|hello|hay|okay|ok|yo)[\s,]+(?:spark|sparks|sparky)\b[\s,.!?:;-]*",
        re.IGNORECASE),
    follow_up=3600.0,
    exits=re.compile(
        r"^\s*(?:ok(?:ay)?[\s,]+)?(?:thanks|thank\s+you|bye|goodbye|good\s*night|cheers|that'?s\s+all)"
        r"[\s,]+sparky?\b[\s,.!?]*$",
        re.IGNORECASE),
    light="spark",
    speaker="spark",
    name="Spark",
    stays=True,
    send_on_silence=True,
    wait=600.0,
    quiet_send=5.0,
)

MODES: Tuple[Mode, ...] = (HOUSE, SPARK)

# Going back to the journal from ANY mode, in so many words: "back to
# journal", "back to journaling", "switch back to journaling", "take me back
# to the journal", "journal mode". Checked for every mode beside its own
# exits, so a new mode has it without asking. Only the whole utterance
# counts: "back to journaling about the move…" is not an exit. Saying it in
# other words is the mode's own fairy's job: its reply can end the mode
# (routes/ear.py, `leave`). Prompt that produced this: "make it such that
# when I say back to journal it takes me back to the journal".
BACK_TO_JOURNAL = re.compile(
    r"^\s*(?:(?:ok(?:ay)?|alright|right|um+|uh+)[\s,]+)?(?:please[\s,]+)?(?:"
    r"(?:(?:let'?s\s+|can\s+we\s+|i\s+want\s+to\s+)?(?:switch|go|get|take\s+me|bring\s+me)(?:ing)?\s+)?"
    r"back\s+to\s+(?:the\s+|my\s+)?journal(?:l?ing)?"
    r"|(?:switch\s+to\s+)?journal(?:l?ing)?\s+mode"
    r")\b(?:[\s,]+please)?[\s,.!?]*$",
    re.IGNORECASE)


def by_kind(kind: str) -> Optional[Mode]:
    return next((mode for mode in MODES if mode.kind == kind), None)


def woken(text: str) -> Optional[Tuple[Mode, str]]:
    """(the mode, what was said after its wake phrase) when `text` opens
    with a mode's wake phrase; None otherwise."""
    for mode in MODES:
        match = mode.wake.match(text or "")
        if match:
            return mode, text[match.end():].strip()
    return None


def is_exit(mode: Mode, text: str) -> bool:
    """Whether `text`, the whole utterance, ends this mode's conversation:
    its own exits ("thanks house"), or going back to the journal."""
    return bool(mode.exits.match(text or "") or BACK_TO_JOURNAL.match(text or ""))

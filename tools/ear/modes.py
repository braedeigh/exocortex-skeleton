"""The conversations the ear can switch into — talking to someone other
than the journal, for a while — as one small table.

The ear's usual job is journaling: what she says gathers into an entry for
the Keeper. A mode is a different listener she wakes by name: "hi house"
opens a conversation with the house fairy (the home's lights). Each mode is
one Mode entry below, saying

  kind            what the ear sends to the server as the entry's kind
                  (routes/ear.py routes on it)
  label           its name on the page ("House")
  wake            the phrase that opens it, as Whisper or Parakeet spell it
  follow_up       seconds the ear keeps listening for this mode after a reply
                  finishes playing, with no wake phrase needed
  exits           phrases that end the conversation early ("thanks house")
  light           the light state while the ear is in the mode
  speaker         whose voice answers (voice/serve.py's voice name)

How a conversation goes (ear.py does it): the wake phrase opens an entry;
words gather in it, exactly as a journal entry gathers, until a close phrase
("send it"); the whole entry is sent; when the reply has finished playing,
the ear listens `follow_up` seconds for more. Talking then opens a new entry
for the same mode; quiet that long, or an exit phrase, and the ear is back
to journaling. Between "send it" and the end of the reply, what she says is
a journal thought, not the mode's. An entry left silent past the draft timeout is NOT sent.

Another mode (a coding session, say) is one more entry in MODES. Pure text,
no audio: tests/test_ear.py covers it.

Prompt that produced this (technical part): "a home bot that activates on
the ear when I say "hi house" or "hello house" and that activates a switch
to a persistent agent fairy".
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
)

MODES: Tuple[Mode, ...] = (HOUSE,)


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
    """Whether `text`, the whole utterance, ends this mode's conversation."""
    return bool(mode.exits.match(text or ""))

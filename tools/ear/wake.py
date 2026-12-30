"""Tell a "hey exo" command, or a "hi house", apart from a plain spoken thought.

ear.py runs every transcript through parse() before sending it: a line that opens
with the wake phrase is a command (sent with kind "command", the phrase stripped),
one that opens with a mode's wake phrase ("hi house", "hey Spark", see
modes.py) is that mode's kind ("house", "spark"), anything else is a note. Pure text, no audio — tests/test_ear.py covers the
spellings Whisper actually produces for the phrase.

Why fuzzy: Whisper has never heard the word "exo", so it writes what it thinks it
heard — "Exo", "echo", "X.O.", "ecso". The owner asked for "commands with hey exo
that aren't just recording", so the matcher takes the common mishearings rather
than making her enunciate.
"""
from __future__ import annotations

import pathlib
import re
import sys
from dataclasses import dataclass

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))   # beside modes.py, however this is imported
import modes  # noqa: E402

# The wake phrase and the ways Whisper spells it. Opening word first, then the
# name, then any punctuation the model put after it.
_WAKE = re.compile(
    r"^\s*(?:hey|hi|hay|ok|okay|yo)[\s,]+"
    r"(?:exo|echo|ecso|exa|ex[\s.-]*o|x[\s.-]*o)\b[\s,.!?:;-]*",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Heard:
    kind: str   # "note", "command", or a mode's kind ("house", "spark")
    text: str   # what to record (the wake phrase removed for a command)


def parse(transcript: str) -> Heard:
    text = (transcript or "").strip()
    woken = modes.woken(text)
    if woken:
        mode, rest = woken
        return Heard(kind=mode.kind, text=rest)
    match = _WAKE.match(text)
    if not match:
        return Heard(kind="note", text=text)
    rest = text[match.end():].strip()
    # "hey exo" with nothing after it is still a command — an empty one the
    # server can answer with a prompt, rather than a note that reads "hey exo".
    return Heard(kind="command", text=rest)

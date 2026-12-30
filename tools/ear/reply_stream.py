#!/usr/bin/env python3
"""Playing the Keeper's reply while it is still being made, so the voice
starts about a second after the words arrive instead of when the last word is
finished.

Two parts:

  HoldBack   decides when enough sound has arrived to start: soon, but not so
             soon that the voice runs dry half-way through a sentence
  main()     a tiny player, run by ear.py as a program of its own: sound comes
             in on its standard input, goes out of the speaker, and it stops
             when the sound does — so "is the Keeper still talking?" is just
             "is this program still running?"

It is a separate program, not a piece of the ear, because the sound library
picks its speaker once, when it loads. Loaded fresh for each reply, it plays
through whatever is chosen now: headphones put on a minute ago count.

It touches ear.py (which starts it and feeds it, _speak_streamed) and
voice/serve.py (which makes the sound). HoldBack is plain Python, tested in
tests/test_ear.py.

Prompt that produced this: "there's also a delay in the keeper responding and
it getting turned into voice text".
"""
from __future__ import annotations

import sys
import threading

WORDS_A_SECOND = 2.6      # slower than the voice usually is, so a reply is guessed long, not short
TIMED_OVER_SECONDS = 0.3  # shorter than this and the speed is a guess
SPARE_SECONDS = 0.3       # kept in hand on top of the sum, for a hiccup


class HoldBack:
    """When may the reply start? As soon as the sound still to be made will be
    ready before the sound already made runs out."""

    def __init__(self, text: str):
        self.expected = len(text.split()) / WORDS_A_SECOND
        self._first = None       # (when, seconds made) at the first piece

    def ready(self, made: float, now: float) -> bool:
        """`made` is the seconds of sound so far, `now` a clock in seconds."""
        if self._first is None:
            self._first = (now, made)
            return False         # one piece says nothing yet about speed
        started, had = self._first
        # One piece can arrive in two halves a moment apart, which would look
        # like a voice made at enormous speed: count them as the first piece.
        if now - started < TIMED_OVER_SECONDS:
            self._first = (started, made)
            return False
        speed = (made - had) / (now - started)     # seconds of sound made per second
        still_to_make = max(0.0, self.expected - made)
        return still_to_make / max(0.01, speed) + SPARE_SECONDS <= made + still_to_make


def main(argv=None) -> int:
    """Play 16-bit one-channel sound from standard input at the rate given."""
    rate = int((sys.argv[1:] if argv is None else argv)[0])
    import sounddevice

    waiting = bytearray()
    lock = threading.Lock()
    all_in = threading.Event()
    done = threading.Event()

    def fill(out, _frames, _time, _status):
        # Asked by the speaker for the next sliver of sound. Nothing ready
        # means silence, not a stop, unless everything has already come in.
        with lock:
            piece = bytes(waiting[:len(out)])
            del waiting[:len(out)]
        out[:len(piece)] = piece
        out[len(piece):] = b"\0" * (len(out) - len(piece))
        if not piece and all_in.is_set():
            raise sounddevice.CallbackStop

    with sounddevice.RawOutputStream(samplerate=rate, channels=1, dtype="int16",
                                     callback=fill, finished_callback=done.set):
        while True:
            piece = sys.stdin.buffer.read1(65536)
            if not piece:
                break
            with lock:
                waiting.extend(piece)
        all_in.set()
        done.wait()
    return 0


if __name__ == "__main__":
    sys.exit(main())

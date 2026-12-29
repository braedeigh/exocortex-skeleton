#!/usr/bin/env python3
"""The ear's pop-up — a small window of its own that appears when you start
talking and puts itself away when you're done.

It shows the same page the browser would (window.py serves it, window.html
is it), but in a native window, because a browser tab cannot bring itself to
the front and a window can. ear.py starts this as a second process beside
the listener and stops it when the listener stops. It touches

  window.py   asks its /state door a few times a second for the picture, and
              shows its page inside the window
  pywebview   the library that makes the native window (on a Mac it is the
              system's own WebKit, the engine Safari uses)

When it shows and hides is decided by Popper below, which has no window and
no clock of its own, so it is tested on its own in tests/test_ear.py:

  show   an entry is open, an entry is being sent, the Keeper is thinking,
         or a new entry just joined the list
  hide   nothing like that has been true for LINGER_SECONDS, so there is
         time to read "In the journal" and the Keeper's reply first

Closing the window with its red button only hides it. It stays away for the
rest of that entry and comes back with the next one.

Prompt that produced this (technical part): "a process running all the time
and it automatically pops up whenever it hears any speech."
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

LINGER_SECONDS = 20.0     # how long the window stays after the last thing happened
ASK_SECONDS = 0.3         # how often the ear is asked for the picture
GONE_AFTER_SECONDS = 10.0 # the ear unreachable this long means it has stopped: so do we


class Popper:
    """Decides, from each picture of the ear, whether the window should be
    up. feed() returns "show", "hide", or None for no change."""

    def __init__(self, linger_seconds: float = LINGER_SECONDS):
        self.linger_seconds = linger_seconds
        self.showing = False
        self.dismissed = False        # closed by hand; stays away until things go quiet
        self._active_until = 0.0
        self._entries_seen = None     # None until the first picture: old entries don't pop it

    @staticmethod
    def busy(picture: dict, wall: float | None = None) -> bool:
        """Something is in flight: words not yet sent, a send under way, the
        Keeper still to answer, or a reply still playing on screen. `wall`
        is the clock time (seconds since 1970) the reply is measured against."""
        draft = picture.get("draft") or {}
        if draft.get("text") or draft.get("live"):
            return True
        if Popper.playing(picture.get("speaking"), time.time() if wall is None else wall):
            return True
        return any(entry.get("status") == "sending" or entry.get("awaiting")
                   for entry in picture.get("entries") or [])

    @staticmethod
    def playing(speaking, wall: float) -> bool:
        """Whether the words of what the ear is saying are still playing:
        their count at its pace, from when it started."""
        if not speaking or not speaking.get("text"):
            return False
        words = len(str(speaking["text"]).split())
        seconds = words * 60.0 / max(1, speaking.get("words_per_minute") or 185)
        return wall < float(speaking.get("started_at") or 0) + seconds

    def feed(self, picture: dict, now: float, wall: float | None = None):
        newest = max((entry.get("n", 0) for entry in picture.get("entries") or []), default=0)
        arrived = self._entries_seen is not None and newest > self._entries_seen
        self._entries_seen = newest
        busy = self.busy(picture, wall)
        if busy or arrived:
            self._active_until = now + self.linger_seconds
        active = now < self._active_until
        # A window closed by hand stays closed while the same entry is still
        # going; once that is over, the next one may pop it again.
        if self.dismissed:
            if busy:
                return None
            self.dismissed = False
            self._active_until = 0.0
            active = False
        if active and not self.showing:
            self.showing = True
            return "show"
        if not active and self.showing:
            self.showing = False
            return "hide"
        return None

    def dismiss(self):
        self.showing = False
        self.dismissed = True


def fetch_picture(state_url: str):
    """The ear's picture, or None when it can't be reached."""
    try:
        with urllib.request.urlopen(state_url, timeout=2.0) as response:
            return json.loads(response.read().decode())
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None


def watch(window, state_url: str, popper: Popper):
    """Ask the ear for its picture a few times a second and show or hide
    the window as Popper says. Ends the whole program when the ear has been
    unreachable for a while, so a stopped ear never leaves a window behind."""
    last_reached = time.monotonic()
    while True:
        time.sleep(ASK_SECONDS)
        picture = fetch_picture(state_url)
        now = time.monotonic()
        if picture is None:
            if now - last_reached > GONE_AFTER_SECONDS:
                window.destroy()
                time.sleep(1.0)
                os._exit(0)      # in case the window library is still holding the program open
            continue
        last_reached = now
        move = popper.feed(picture, now)
        if move == "show":
            window.show()
        elif move == "hide":
            window.hide()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: popup.py <the window address ear.py prints>", file=sys.stderr)
        return 2
    page_url = argv[0]
    state_url = page_url.replace("/?k=", "/state?k=", 1)
    import webview   # pywebview; imported here so the tests can use Popper without it

    popper = Popper()
    # Starts hidden, floats above other windows, and is sized like a note:
    # it is something to glance at, not a place to work.
    window = webview.create_window("The ear", page_url, width=460, height=640, min_size=(360, 420),
                                   hidden=True, on_top=True, background_color="#14101e")

    def closed_by_hand():
        # The red button hides instead of quitting: returning False cancels
        # the close, and the window is put away until the next entry.
        popper.dismiss()
        window.hide()
        return False

    window.events.closing += closed_by_hand
    # The library runs the window on the main thread and `watch` beside it,
    # started only once the window exists.
    webview.start(watch, (window, state_url, popper))
    return 0


if __name__ == "__main__":
    sys.exit(main())

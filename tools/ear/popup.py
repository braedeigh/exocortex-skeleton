#!/usr/bin/env python3
"""The ear's pop-up — a window that covers the screen when you start talking
and puts itself away when you're done.

It shows the same page the browser would (window.py serves it, window.html
is it), but in a native window, because a browser tab cannot bring itself to
the front and a window can. ear.py starts this as a second process beside
the listener and stops it when the listener stops. It touches

  window.py   asks its /state door a few times a second for the picture, and
              shows its page inside the window
  pywebview   the library that makes the native window (on a Mac it is the
              system's own WebKit, the engine Safari uses)
  AppKit      the Mac's own window calls, through pywebview's native window,
              to come up without taking the keyboard (see show_quietly)

The window has no title bar and is the size of the main screen, floating
above everything, on every desktop and over apps in full screen — not
macOS's own full-screen mode, which moves to a Space of its own with an
animation. It comes up WITHOUT taking the keyboard from
the app she is typing in; clicking into the page gives it the keyboard.
Every Mac-only step prints what it did (the installed ear's log is
~/.local/share/exo-ear/ear.log), and falls back loudly when it can't.

When it shows and hides is decided by Popper below, which has no window and
no clock of its own, so it is tested on its own in tests/test_ear.py:

  show   an entry is open or words are arriving, an entry is being sent,
         the Keeper is thinking, a reply is still playing on the page, a
         new entry just joined the list, or the ear has just gone paused —
         that last one so Resume, which lives on this page, can be reached
  hide   nothing like that has been true for LINGER_SECONDS, so there is
         time to read "In the journal" and the Keeper's reply first

The page's Hide button and Esc put it away (through the `hide` the page is
given, PageApi below); so does Cmd-W. It stays away for the rest of that
entry and comes back with the next one.

Prompt that produced this (technical part): "a process running all the time
and it automatically pops up whenever it hears any speech"; "i want it to
pop up as full screen"; "have to click into the popup"; show it everywhere, over full-screen apps too.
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
        self._was_paused = None       # None until the first picture: a pause already on then still counts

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
        # Come up when the ear falls silent, so Resume can be reached. While
        # paused nothing is ever in flight, so nothing below would ever pop the
        # window again — and the Resume button lives on that page. A pause left
        # on also outlives a restart, which made a paused ear look like a
        # broken one: it came back at login recording nothing, with the only
        # sign of it in the log. So a pause that is new to us — including one
        # already on in the very first picture — shows the window for the usual
        # linger, long enough to read "Paused" and press Resume, then it goes.
        paused = picture.get("state") == "paused"
        just_paused = paused and paused != self._was_paused
        self._was_paused = paused
        busy = self.busy(picture, wall)
        if busy or arrived or just_paused:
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


def log(message: str):
    print(f"pop-up: {message}", flush=True)


def no_dock_icon():
    """Keep the pop-up out of the Dock. pywebview makes its process a
    regular app (a Python icon in the Dock); an "accessory" app has no Dock
    icon but its windows still show and still take the keyboard on a click."""
    try:
        import AppKit
        from PyObjCTools import AppHelper
    except ImportError:
        return

    def accessory():
        try:
            AppKit.NSApplication.sharedApplication().setActivationPolicy_(1)   # 1 = accessory
            log("no Dock icon (accessory app)")
        except Exception as exc:
            log(f"could not take the Dock icon away ({exc!r})")
    AppHelper.callAfter(accessory)


def show_quietly(window):
    """Bring the window up without taking the keyboard from the app she is
    in. pywebview's own show() makes it the key window and activates the
    app (makeKeyAndOrderFront + activateIgnoringOtherApps), which would
    steal her typing; this orders the native window to the front instead
    (orderFrontRegardless) and leaves the keyboard where it was. If that
    fails, it falls back to show() and says so."""
    try:
        import AppKit
        from PyObjCTools import AppHelper
    except ImportError as exc:
        log(f"no AppKit ({exc}); showing the usual way, which takes the keyboard")
        window.show()
        return

    def front():
        # AppKit calls belong on the main thread; AppHelper.callAfter runs this there.
        try:
            app = AppKit.NSApplication.sharedApplication()
            app.unhideWithoutActivation()          # in case hide_quietly hid the app
            join_every_space(window.native)
            window.native.orderFrontRegardless()
            log("shown without taking the keyboard (orderFrontRegardless)")
        except Exception as exc:
            log(f"the quiet way failed ({exc!r}); showing the usual way, which takes the keyboard")
            window.show()
    AppHelper.callAfter(front)


# Show on every desktop, and over an app in macOS full screen. These are two
# of the Mac's window "collection behaviour" flags: canJoinAllSpaces (1 << 0)
# puts the window on every Space, fullScreenAuxiliary (1 << 8) lets it sit on
# top of a full-screen app's Space. Without them it only shows on the desktop
# it was made on.
EVERY_SPACE = (1 << 0) | (1 << 8)
_joined = False


def join_every_space(native):
    """Set the window to show on every desktop and over full-screen apps,
    once. Called on the main thread from show_quietly; says what it did."""
    global _joined
    if _joined:
        return
    _joined = True
    try:
        native.setCollectionBehavior_(native.collectionBehavior() | EVERY_SPACE)
        log("set to show on every desktop and over full-screen apps")
    except Exception as exc:
        log(f"could not set it to show on every desktop ({exc!r}); it shows on the current one only")


def hide_quietly(window):
    """Put the window away and hand the keyboard back. If she had clicked in,
    this app is the active one; hiding the app (not just the window) lets
    macOS give the keyboard back to the app she was in before."""
    window.hide()
    try:
        import AppKit
        from PyObjCTools import AppHelper
    except ImportError:
        return

    def give_back():
        try:
            app = AppKit.NSApplication.sharedApplication()
            if app.isActive():
                app.hide_(None)
                log("hidden, and the keyboard handed back")
        except Exception as exc:
            log(f"hidden, but handing the keyboard back failed ({exc!r})")
    AppHelper.callAfter(give_back)


def fill_screen(window):
    """Size the window to the main screen, at its top left corner. Used when
    the screen size wasn't known before the window started."""
    import webview
    try:
        screen = webview.screens[0]
        window.move(0, 0)
        window.resize(int(screen.width), int(screen.height))
        log(f"sized to the screen on first show: {int(screen.width)}x{int(screen.height)}")
    except Exception as exc:
        log(f"could not size it to the screen ({exc!r}); it stays the size it started")


def main_screen_size():
    """The main screen's size in points, read from macOS directly (not
    through pywebview, which would start its whole Mac side to answer).
    Returns (width, height, known); a guess of 1280x800 when it can't say,
    and the window is then sized on first show (fill_screen)."""
    try:
        import AppKit
        frame = AppKit.NSScreen.mainScreen().frame()
        width, height = int(frame.size.width), int(frame.size.height)
        log(f"covering the main screen: {width}x{height}")
        return width, height, True
    except Exception as exc:
        log(f"screen size not known yet ({exc!r}); starting at 1280x800, sized on first show")
        return 1280, 800, False


class PageApi:
    """What the page may call: window.pywebview.api.hide(), from its Hide
    button and the Esc key. The window has no title bar, so this is the
    way it goes away. Only public methods are offered to the page."""

    def __init__(self, popper: "Popper"):
        self._popper = popper
        self._window = None

    def hide(self):
        self._popper.dismiss()
        if self._window is not None:
            hide_quietly(self._window)
            log("put away from the page (Hide or Esc)")


def watch(window, state_url: str, popper: Popper, sized: bool = True):
    """Ask the ear for its picture a few times a second and show or hide
    the window as Popper says. Ends the whole program when the ear has been
    unreachable for a while, so a stopped ear never leaves a window behind."""
    log("watching the ear")
    no_dock_icon()
    parent = os.getppid()         # the ear that started this pop-up
    last_reached = time.monotonic()
    reached_once = False          # the first answer, and the first silence, are logged once each
    missed_once = False
    while True:
        time.sleep(ASK_SECONDS)
        # Leave with the ear that started us. A new ear comes back on the
        # same address within seconds, so without this an old pop-up would
        # keep watching it and every reinstall would add one more.
        if os.getppid() != parent:
            log("the ear that started this pop-up has stopped; so does this one")
            window.destroy()
            time.sleep(1.0)
            os._exit(0)
        picture = fetch_picture(state_url)
        now = time.monotonic()
        if picture is None:
            if not missed_once:
                missed_once = True
                log(f"the ear didn't answer at {state_url.split('?')[0]}; asking again")
            if now - last_reached > GONE_AFTER_SECONDS:
                window.destroy()
                time.sleep(1.0)
                os._exit(0)      # in case the window library is still holding the program open
            continue
        last_reached = now
        if not reached_once:
            reached_once = True
            log(f"reached the ear; it is {picture.get('state')!r}")
        move = popper.feed(picture, now)
        if move:
            log(f"{move}: {'something is in flight' if move == 'show' else 'quiet for a while'}")
        if move == "show":
            if not sized:
                fill_screen(window)
                sized = True
            show_quietly(window)
        elif move == "hide":
            hide_quietly(window)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: popup.py <the window address ear.py prints>", file=sys.stderr)
        return 2
    page_url = argv[0]
    state_url = page_url.replace("/?k=", "/state?k=", 1)
    # Say it started, before anything that could fail or hang, so the log
    # always shows whether this new pop-up ran at all.
    log(f"starting (python {sys.version.split()[0]}, {sys.executable})")
    import webview   # pywebview; imported here so the tests can use Popper without it
    log(f"pywebview {getattr(webview, '__version__', '?')} loaded")

    popper = Popper()
    api = PageApi(popper)
    width, height, sized = main_screen_size()
    # No title bar (frameless), not draggable by its page (easy_drag off, so
    # selecting words in the box doesn't move the window), floating above
    # other windows, hidden until she speaks.
    window = webview.create_window("The ear", page_url, x=0, y=0, width=width, height=height,
                                   frameless=True, easy_drag=False, on_top=True, hidden=True,
                                   focus=True, js_api=api, background_color="#14101e")
    api._window = window

    def closed_by_hand():
        # Cmd-W hides instead of quitting: returning False cancels the close,
        # and the window is put away until the next entry.
        popper.dismiss()
        hide_quietly(window)
        return False

    window.events.closing += closed_by_hand
    # The library runs the window on the main thread and `watch` beside it,
    # started only once the window exists.
    log("window made, hidden until you speak; handing over to pywebview")
    webview.start(watch, (window, state_url, popper, sized))
    return 0


if __name__ == "__main__":
    sys.exit(main())

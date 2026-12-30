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
  (none) she has minimized it: the bar at the bottom stays until she pulls
         it back up

The minimizer in the page's top right corner drops the window to a bar at the
bottom of the screen (through the `minimize` the page is given, PageApi
below); so do Esc and Cmd-W. The bar shows what the ear is doing in one line
and is itself the button that pulls the window back up, full screen. While it
is the bar it stays the bar, whatever the ear is doing, until she pulls it up:
minimizing is a standing choice, not a pause. Pulled back up, it puts itself
away when things go quiet, as it always did.

Prompt that produced this (technical part): "a process running all the time
and it automatically pops up whenever it hears any speech"; "i want it to
pop up as full screen"; "have to click into the popup"; show it everywhere, over full-screen apps too;
"i want the hide button to be more like, a minimizer bar up in the corner, and
i want if i've minimized it, i can pull it back up from the bar at the botton".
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
BAR_HEIGHT = 56           # how tall the window is once minimized: the bar at the bottom


class Popper:
    """Decides, from each picture of the ear, whether the window should be
    up. feed() returns "show", "hide", or None for no change."""

    def __init__(self, linger_seconds: float = LINGER_SECONDS):
        self.linger_seconds = linger_seconds
        self.showing = False
        self.minimized = False        # dropped to the bar by hand; stays there until pulled up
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
        # Minimized: the bar at the bottom stays, whatever the ear is doing,
        # until she pulls it back up. Minimizing is a standing choice, not a
        # pause — the full screen doesn't return on its own — so none of the
        # showing and hiding below applies and the window is left as it is.
        if self.minimized:
            return None
        busy = self.busy(picture, wall)
        if busy or arrived or just_paused:
            self._active_until = now + self.linger_seconds
        active = now < self._active_until
        if active and not self.showing:
            self.showing = True
            return "show"
        if not active and self.showing:
            self.showing = False
            return "hide"
        return None

    def minimize(self):
        """She pressed the minimizer: the window becomes the bar at the bottom
        and stays there. It is still on screen, so `showing` stays true."""
        self.minimized = True
        self.showing = True

    def restore(self, now: float):
        """She pulled the bar back up: full screen again, and the wait before
        it puts itself away starts over from now, so from here it behaves as
        it always did — gone once things have been quiet for a while."""
        self.minimized = False
        self.showing = True
        self._active_until = now + self.linger_seconds


def fetch_picture(state_url: str):
    """The ear's picture, or None when it can't be reached."""
    try:
        with urllib.request.urlopen(state_url, timeout=2.0) as response:
            return json.loads(response.read().decode())
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None


def log(message: str):
    print(f"pop-up: {message}", flush=True)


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


def change_shape(window, shape, said: str):
    """Change the window's size or where it sits, on the main thread, and say
    what it did. Every change of shape goes through here: asked from the
    watching thread the Mac quietly ignores it and the window stays exactly as
    it was — measured, not guessed, and it looks like nothing happened at all.
    AppHelper.callAfter hands the work to the main thread, where the Mac's
    window calls belong, the same way show_quietly does."""
    def apply():
        try:
            shape()
            log(said)
        except Exception as exc:
            log(f"could not change the window's shape ({exc!r}); it stays as it was")
    try:
        from PyObjCTools import AppHelper
    except ImportError:
        apply()        # no Mac window layer: there is no main thread to hand it to
        return
    AppHelper.callAfter(apply)


def fill_screen(window):
    """Size the window to the main screen, at its top left corner. Used when
    the screen size wasn't known before the window started."""
    import webview
    try:
        screen = webview.screens[0]
    except Exception as exc:
        log(f"could not size it to the screen ({exc!r}); it stays the size it started")
        return
    width, height = int(screen.width), int(screen.height)

    def shape():
        window.move(0, 0)
        window.resize(width, height)
    change_shape(window, shape, f"sized to the screen on first show: {width}x{height}")


def screen_now(fallback):
    """The main screen's size right now, falling back to what was measured at
    startup. Asked again at each change of shape because it can move: a
    monitor plugged in, a resolution changed."""
    try:
        import AppKit
        frame = AppKit.NSScreen.mainScreen().frame()
        return int(frame.size.width), int(frame.size.height)
    except Exception:
        return fallback


def shrink_to_bar(window, fallback):
    """Make the window the bar: the full width of the screen, a strip tall, at
    the bottom. Made short first and then moved down — moved while still full
    height, the Mac would hold it inside the screen and put it back. It comes
    to rest just above the Dock rather than at the very bottom edge, for that
    same reason: a window is kept inside the area the Mac leaves usable."""
    width, height = screen_now(fallback)

    def shape():
        window.resize(width, BAR_HEIGHT)
        window.move(0, height - BAR_HEIGHT)
    change_shape(window, shape, f"minimized to the bar along the bottom ({width}x{BAR_HEIGHT})")


def grow_to_screen(window, fallback):
    """Put the window back to the size of the screen, from the bar. Moved to
    the top left first and then grown — the opposite order to shrinking, and
    for the same reason."""
    width, height = screen_now(fallback)

    def shape():
        window.move(0, 0)
        window.resize(width, height)
    change_shape(window, shape, f"pulled back up to the whole screen ({width}x{height})")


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
    """What the page may call: window.pywebview.api.minimize(), from the
    minimizer in the corner and the Esc key, and .restore() from the bar at
    the bottom. The window has no title bar, so this is how it changes shape.
    Only public methods are offered to the page."""

    def __init__(self, popper: "Popper", screen: tuple):
        self._popper = popper
        self._window = None
        self._screen = screen       # the screen as measured at startup, as a fallback

    def minimize(self):
        self._popper.minimize()
        if self._window is not None:
            shrink_to_bar(self._window, self._screen)

    def restore(self):
        # time.monotonic() is the same clock watch() measures the wait with.
        self._popper.restore(time.monotonic())
        if self._window is not None:
            grow_to_screen(self._window, self._screen)


def watch(window, state_url: str, popper: Popper, sized: bool = True):
    """Ask the ear for its picture a few times a second and show or hide
    the window as Popper says. Ends the whole program when the ear has been
    unreachable for a while, so a stopped ear never leaves a window behind."""
    log("watching the ear")
    last_reached = time.monotonic()
    reached_once = False          # the first answer, and the first silence, are logged once each
    missed_once = False
    while True:
        time.sleep(ASK_SECONDS)
        # Go when the ear that started us is gone. Waiting for its page to
        # stop answering (below) isn't enough on its own: a restart puts a new
        # ear on the same address within a second or two, and the old pop-up
        # would happily attach to it and stay for good. A process whose parent
        # has died is handed to launchd, so a parent of 1 means our ear is
        # gone, whatever killed it.
        if os.getppid() == 1:
            log("the ear that started this pop-up has gone; stopping too")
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
    width, height, sized = main_screen_size()
    api = PageApi(popper, (width, height))
    # No title bar (frameless), not draggable by its page (easy_drag off, so
    # selecting words in the box doesn't move the window), floating above
    # other windows, hidden until she speaks.
    window = webview.create_window("The ear", page_url, x=0, y=0, width=width, height=height,
                                   frameless=True, easy_drag=False, on_top=True, hidden=True,
                                   focus=True, js_api=api, background_color="#14101e")
    api._window = window

    def closed_by_hand():
        # Cmd-W minimizes instead of quitting: returning False cancels the
        # close, and the window drops to the bar at the bottom. The page
        # follows the window's own height, so it draws itself as the bar
        # without being told (see fitShape in window.html).
        popper.minimize()
        shrink_to_bar(window, (width, height))
        return False

    window.events.closing += closed_by_hand
    # The library runs the window on the main thread and `watch` beside it,
    # started only once the window exists.
    log("window made, hidden until you speak; handing over to pywebview")
    webview.start(watch, (window, state_url, popper, sized))
    return 0


if __name__ == "__main__":
    sys.exit(main())

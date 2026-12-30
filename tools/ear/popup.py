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

  open   something pressed the ear's open-window door — the opener app in the
         Dock or the Finder sidebar (open_the_ear_app in ear.py)
  show   an entry is open or words are arriving, an entry is being sent,
         the Keeper is thinking, a reply is still playing on the page, a
         new entry just joined the list, or the ear has just gone paused —
         that last one so Resume, which lives on this page, can be reached
  hide   nothing like that has been true for LINGER_SECONDS, so there is
         time to read "In the journal" and the Keeper's reply first
  (none) she put it where it is — minimized, or opened by hand — so it stays
         there until she says otherwise

Four ways it can be, and one rule between them: what the ear opened it closes
again once things go quiet, and what she opened stays until she puts it away.

  up        the ear popped it up because something is happening; it puts
            itself away after LINGER_SECONDS of quiet
  the bar   the minimizer in the page's top right corner (also Esc, also
            Cmd-W) dropped it to a strip at the bottom of the screen, showing
            what the ear is doing in one line. The bar is itself the button
            that opens it again, and it stays a bar until she does
  open      she opened it herself, from the bar or from the menu bar: it
            stays full screen until she closes or minimizes it
  closed    the × beside the minimizer put it away completely. Not a standing
            choice — the next entry pops it up again, which is how talking
            brings it back

Closed, the dot in the Mac's menu bar (MenuBar below) is the only way back:
one click opens the window, the next closes it, and its colour is what the ear
is doing. The app has no Dock icon to click instead — it is a listener.

Prompt that produced this (technical part): "a process running all the time
and it automatically pops up whenever it hears any speech"; "i want it to
pop up as full screen"; "have to click into the popup"; show it everywhere, over full-screen apps too;
"i want the hide button to be more like, a minimizer bar up in the corner, and
i want if i've minimized it, i can pull it back up from the bar at the botton";
"i need to be able to close and open it".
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
        # The three states she can put the window in by hand. The rule they
        # follow: what the ear opened, the ear closes once things go quiet;
        # what she opened stays until she puts it away.
        self.minimized = False        # dropped to the bar; stays there until opened
        self.held_open = False        # opened by hand; stays up until closed or minimized
        self.closed = False           # closed by hand; the next entry may pop it again
        self._active_until = 0.0
        self._entries_seen = None     # None until the first picture: old entries don't pop it
        self._was_paused = None       # None until the first picture: a pause already on then still counts
        self._opens_seen = None        # None until the first picture: an older ask doesn't open it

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
        # Asked for by name: the opener app in the Dock or the Finder sidebar
        # pressed the ear's open-window door, which counts the asks up. Opening
        # from there is her opening it, so it is held open like any other.
        opens = int(picture.get("open_window") or 0)
        asked_to_open = self._opens_seen is not None and opens > self._opens_seen
        self._opens_seen = opens
        if asked_to_open:
            # Always "open", whatever it was doing. Closed it has to appear;
            # minimized it has to grow from the bar back to the whole screen,
            # which is still a change even though it was already on screen.
            self.open_full()
            return "open"
        # Put there by hand, so it stays put: the bar at the bottom, or the
        # window she opened herself. Neither is a pause — nothing the ear does
        # changes them — so none of the showing and hiding below applies and
        # the window is left exactly as it is.
        if self.minimized or self.held_open:
            return None
        busy = self.busy(picture, wall)
        if busy or arrived or just_paused:
            self._active_until = now + self.linger_seconds
        active = now < self._active_until
        # Closed by hand: it stays away while the entry she closed it on is
        # still going — reappearing a moment later is what makes a close feel
        # broken. Once that is over the next entry may pop it again, which is
        # how talking brings it back.
        if self.closed:
            if busy:
                return None
            self.closed = False
            self._active_until = 0.0
            active = False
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
        self.held_open = False
        self.closed = False
        self.showing = True

    def open_full(self):
        """She opened it herself — pulled the bar up, or clicked the ear in
        the menu bar. It stays full screen until she closes or minimizes it:
        she asked for it open, so it is not for the ear to take it away while
        she is reading."""
        self.minimized = False
        self.closed = False
        self.held_open = True
        self.showing = True

    def close(self):
        """She closed it: away completely, no bar left behind. Not a standing
        choice — the next entry pops it up again, which is how talking brings
        it back."""
        self.minimized = False
        self.held_open = False
        self.closed = True
        self.showing = False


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


# The ear in the menu bar, tinted with what it is doing — the same colours as
# the page and the bulb, in the Mac's own dark-background menu bar, so the dark
# half of the palette is the one used here.
STATE_COLOURS = {
    "listening": (0.553, 0.518, 0.600), "hearing": (0.353, 0.663, 0.902),
    "drafting": (0.310, 0.761, 0.706), "heard": (0.725, 0.545, 0.910),
    "thinking": (0.878, 0.498, 0.816), "sent": (0.388, 0.773, 0.478),
    "saved": (0.878, 0.659, 0.290), "offline": (0.941, 0.463, 0.431),
    "paused": (0.553, 0.518, 0.600),
}


class MenuBar:
    """The ear's dot in the Mac's menu bar: the one thing that is always there
    to click, since the app has no icon in the Dock (it is a listener, not a
    place to click — see LSUIElement in ear.py's app_info). Clicking it opens
    the window or closes it again; its colour is what the ear is doing.

    The status item and its click handler are both held here on purpose: let
    go of either and the Mac takes the dot out of the menu bar again."""

    DOT = "●"

    def __init__(self, on_click):
        self._item = None
        self._handler = None
        self._state = None
        self._on_click = on_click

    def put_up(self):
        """Make the dot, on the main thread — menu bar calls are window calls.
        Said in the log either way, because a missing dot is otherwise a
        silent loss of the only way back to a closed window."""
        try:
            import AppKit
            from PyObjCTools import AppHelper
        except ImportError as exc:
            log(f"no AppKit ({exc}); no ear in the menu bar, so a closed window "
                f"comes back only when you talk")
            return

        on_click = self._on_click

        class Clicked(AppKit.NSObject):
            def clicked_(self, _sender):
                on_click()

        def make():
            try:
                self._handler = Clicked.alloc().init()
                bar = AppKit.NSStatusBar.systemStatusBar()
                self._item = bar.statusItemWithLength_(AppKit.NSVariableStatusItemLength)
                button = self._item.button()
                button.setTitle_(self.DOT)
                button.setToolTip_("The ear — click to open or close its window")
                button.setTarget_(self._handler)
                button.setAction_("clicked:")
                log("the ear is in the menu bar; click it to open or close the window")
            except Exception as exc:
                log(f"could not put the ear in the menu bar ({exc!r}); a closed window "
                    f"comes back only when you talk")
        AppHelper.callAfter(make)

    def show_state(self, state: str):
        """Tint the dot with the ear's state. Only on a change, because this
        is asked a few times a second."""
        if state == self._state or self._item is None:
            return
        self._state = state
        colour = STATE_COLOURS.get(state)
        if colour is None:
            return
        try:
            import AppKit
            from PyObjCTools import AppHelper
        except ImportError:
            return

        def tint():
            try:
                red, green, blue = colour
                painted = AppKit.NSAttributedString.alloc().initWithString_attributes_(
                    self.DOT, {AppKit.NSForegroundColorAttributeName:
                               AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(red, green, blue, 1.0)})
                self._item.button().setAttributedTitle_(painted)
            except Exception:
                pass        # the dot stays the colour it was; not worth a line each time
        AppHelper.callAfter(tint)


class PageApi:
    """What the page may call: window.pywebview.api.minimize(), from the
    minimizer in the corner and the Esc key; .restore() from the bar at the
    bottom; and .close(), from the × beside the minimizer. The window has no
    title bar, so this is how it is opened, put away and changed in shape.
    Only public methods are offered to the page.

    The same three are what the menu bar dot drives (see main), so there is
    one way of opening and closing the window however she asked for it."""

    def __init__(self, popper: "Popper", screen: tuple):
        self._popper = popper
        self._window = None
        self._screen = screen       # the screen as measured at startup, as a fallback

    def minimize(self):
        self._popper.minimize()
        if self._window is not None:
            shrink_to_bar(self._window, self._screen)

    def restore(self):
        self._popper.open_full()
        if self._window is not None:
            grow_to_screen(self._window, self._screen)

    def close(self):
        self._popper.close()
        if self._window is not None:
            hide_quietly(self._window)
            log("closed from the page; the ear in the menu bar opens it again")

    def open(self):
        """Open it full screen from wherever it was — closed, or the bar."""
        self._popper.open_full()
        if self._window is not None:
            grow_to_screen(self._window, self._screen)
            show_quietly(self._window)


def watch(window, state_url: str, popper: Popper, sized: bool = True, menu_bar=None,
          width_hint: int = 1280, height_hint: int = 800):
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
        if menu_bar is not None:
            menu_bar.show_state(str(picture.get("state") or ""))
        if not reached_once:
            reached_once = True
            log(f"reached the ear; it is {picture.get('state')!r}")
        move = popper.feed(picture, now)
        if move:
            log(f"{move}: " + {"show": "something is in flight",
                               "hide": "quiet for a while",
                               "open": "asked for by name"}[move])
        if move in ("show", "open"):
            if not sized:
                fill_screen(window)
                sized = True
            if move == "open":
                grow_to_screen(window, (width_hint, height_hint))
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

    # The menu bar dot: one click opens the window, the next closes it. It is
    # the only way back to a window she has closed, short of talking.
    def dot_clicked():
        if popper.showing:
            api.close()
        else:
            api.open()
    menu_bar = MenuBar(dot_clicked)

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
    menu_bar.put_up()
    webview.start(watch, (window, state_url, popper, sized, menu_bar, width, height))
    return 0


if __name__ == "__main__":
    sys.exit(main())

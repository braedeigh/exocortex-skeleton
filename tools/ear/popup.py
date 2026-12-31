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
  mac_window.py  the ordinary-Mac-window parts: the Dock icon, minimizing, and
              remembering where she drags it

The window has a normal title bar, floats above everything, and shows on every
desktop and over apps in full screen — not macOS's own full-screen mode,
which moves to a Space of its own with an animation. It comes up WITHOUT
taking the keyboard from the app she is typing in; clicking into the page
gives it the keyboard. Every Mac-only step prints what it did (the installed
ear's log is ~/.local/share/exo-ear/ear.log), and falls back loudly when it
can't.

Two sizes, and the Mac decides which one by whether she is at the keyboard:

  little   where she last dragged it, at the size she left it. Until she has
           moved it: PANEL_WIDTH x PANEL_HEIGHT, off the right edge of
           the screen and centred down it, so it is beside what she is
           working in rather than on top of it
  big      the whole screen: the across-the-room view, which is what the
           state colour was sized for (she checks it from bed)

Which one is chosen at the moment it shows, by seconds_since_touch(): under
BIG_AFTER_SECONDS since she last touched the keyboard or the mouse, she is
working, so it comes up little; longer than that she is away from the
machine, so it comes up big. Speech is not an input event, so narrating from
across the room keeps that number climbing, which is what makes the rule work.

The size is settled once per show and never judged again while it is up — a
window that resized itself under her eyes mid-reply would be horrible. One
exception, in one direction only: the big view drops to the panel when she
touches the keyboard, because the whole screen is in the way the moment she
starts typing. Little never grows on its own, so the two cannot flap.

When it shows and hides is decided by Popper below, which has no window and
no clock of its own, so it is tested on its own in tests/test_ear.py:

  open   something pressed the ear's open-window door — the opener app in the
         Dock or the Finder sidebar (open_the_ear_app in ear.py)
  show   an entry is open or words are arriving, an entry is being sent,
         the Keeper is thinking, a reply is still playing on the page, a
         new entry just joined the list, or the ear has just gone paused —
         that last one so Resume, which lives on this page, can be reached
  shrink the big view is up and she has come back to the keyboard
  hide   nothing like that has been true for LINGER_SECONDS, so there is
         time to read "In the journal" and the Keeper's reply first
  (none) she opened it herself, so it stays until she says otherwise

Three ways it can be, and one rule between them: what the ear opened it closes
again once things go quiet, and what she opened stays until she puts it away.

  up        the ear popped it up because something is happening, little or big
            by the rule above; it puts itself away after LINGER_SECONDS of
            quiet
  open      she opened it herself, from the menu bar. It comes up little,
            because clicking the dot means she is right there at the machine,
            and it stays until she puts it away
  away      the red button (also Esc, Cmd-W and Cmd-Q) put it away into the
            menu bar. Not a standing choice — the next entry pops it up
            again, which is how talking brings it back

            The yellow button is the same, except that the Dock holds it.

Away, a click on its Dock icon opens it, and so does the dot in the Mac's menu
bar (MenuBar below): one click opens the window, the next puts it away, and its
colour is what the ear is doing. Run as plain Python there is no Dock icon, and
the dot is the only one of the two.

Prompt that produced this (technical part): "a process running all the time
and it automatically pops up whenever it hears any speech"; "have to click
into the popup"; show it everywhere, over full-screen apps too; "i need to be
able to close and open it"; "i want it to just be like a little popup centered
on like the right side of the screen such that it shows it's listening and
like the colors and stuff"; "i want it to pop up big style if i'm not actively
using my computer and little style if i am".
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

import mac_window

LINGER_SECONDS = 20.0     # how long the window stays after the last thing happened
ASK_SECONDS = 0.3         # how often the ear is asked for the picture
GONE_AFTER_SECONDS = 10.0 # the ear unreachable this long means it has stopped: so do we

# The little panel: how big it is, and how far it sits off the right edge of
# the screen. It is centred down that edge — shrink_to_panel works the top out
# from the screen's height, so it stays centred on whatever screen it is on.
PANEL_WIDTH = 360
PANEL_HEIGHT = 440
PANEL_MARGIN = 24
# Away from the keyboard this long and the window opens big instead of little.
BIG_AFTER_SECONDS = 180.0
# A touch this recent means she is back at the keyboard, which drops the big
# view to the panel. Comfortably above ASK_SECONDS, so a touch is never missed.
TOUCH_SECONDS = 2.0


_said_no_idle = False


def seconds_since_touch():
    """How long since she last touched the keyboard or the mouse, anywhere on
    the Mac. This is the one thing that tells the big view from the little one.

    Speech is not an input event, so narrating from across the room lets this
    number keep climbing, which is exactly what the rule needs. Returns None
    where the Mac won't say — said in the log once rather than at every show —
    and the caller then opens little, the safer of the two to be wrong about.

    Prompt that produced this: "i want it to pop up big style if i'm not
    actively using my computer and little style if i am"."""
    global _said_no_idle
    try:
        import Quartz
        return float(Quartz.CGEventSourceSecondsSinceLastEventType(
            Quartz.kCGEventSourceStateCombinedSessionState, Quartz.kCGAnyInputEventType))
    except Exception as exc:
        if not _said_no_idle:
            _said_no_idle = True
            log(f"the Mac won't say how long since you touched it ({exc!r}); "
                f"the window always opens little")
        return None


class Popper:
    """Decides, from each picture of the ear, whether the window should be up
    and how big. feed() returns "show", "hide", "open", "shrink", or None for
    no change."""

    def __init__(self, linger_seconds: float = LINGER_SECONDS,
                 big_after: float = BIG_AFTER_SECONDS, idle=None):
        self.linger_seconds = linger_seconds
        self.big_after = big_after
        # How long since she touched the keyboard. The tests hand in their own
        # so they can decide the answer; the real one reads it from the Mac.
        self._idle = seconds_since_touch if idle is None else idle
        self.showing = False
        # The two states she can put the window in by hand. The rule they
        # follow: what the ear opened, the ear closes once things go quiet;
        # what she opened stays until she puts it away.
        self.held_open = False        # opened by hand; stays up until she puts it away
        self.closed = False           # put away by hand; the next entry may pop it again
        # Which size it is in, and whether that was her choice. A size she
        # picked herself is never taken back off her while the window is up.
        self.size = "little"
        self.size_by_hand = False
        self._active_until = 0.0
        self._entries_seen = None     # None until the first picture: old entries don't pop it
        self._was_paused = None       # None until the first picture: a pause already on then still counts
        self._opens_seen = None        # None until the first picture: an older ask doesn't open it
        self._notices_seen = None      # notice keys in the last picture; None until the first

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
        # A session newly waiting on her (a notice she hasn't heard) pops the
        # window like a new entry, so she sees who it is and can click it —
        # any time, silently, unless the page's Silence switch is on. Prompts:
        # "I need the Questions to like pop up on the left of the ear"; "I
        # want for plans like that to be able to pop up on the ear".
        unheard = {n.get("key") for n in picture.get("notices") or [] if not n.get("heard")}
        if (self._notices_seen is not None and unheard - self._notices_seen
                and not picture.get("notices_quiet")):
            arrived = True
        self._notices_seen = unheard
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
            # Always "open", whatever it was doing. Away it has to appear, and
            # up in the big view it has to come back to the panel, which is
            # still a change even though it was already on screen.
            self.open_by_hand()
            return "open"
        # She came back to the keyboard while the big view was up: drop to the
        # panel, because the whole screen is in the way the moment she starts
        # typing. One direction only — little never grows on its own — so the
        # two sizes cannot flap. A size she chose herself is left alone.
        if self.showing and self.size == "big" and not self.size_by_hand:
            idle = self._idle()
            if idle is not None and idle < TOUCH_SECONDS:
                self.size = "little"
                return "shrink"
        # Opened by hand, so it stays put. It is not a pause — nothing the ear
        # does changes it — so none of the showing and hiding below applies and
        # the window is left exactly as it is.
        if self.held_open:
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
            # The size is settled here, once, and not judged again while it is
            # up: a window that resized itself mid-reply would be horrible.
            self.size = self.size_now()
            self.size_by_hand = False
            return "show"
        if not active and self.showing:
            self.showing = False
            return "hide"
        return None

    def size_now(self) -> str:
        """Which size to come up in: little if she is at the keyboard, big if
        she is away from the machine. Asked once, at the moment of showing."""
        idle = self._idle()
        if idle is None:
            return "little"
        return "big" if idle >= self.big_after else "little"

    def resize_by_hand(self, size: str):
        """She pressed the size button in the corner. Her choice stands: the
        rule that drops big to little when she touches the keyboard leaves a
        size she picked herself alone, until the window goes away and the next
        show settles it afresh."""
        self.size = size
        self.size_by_hand = True

    def open_by_hand(self):
        """She opened it herself — clicked the ear in the menu bar, or the
        opener app in the Dock. It comes up little, because asking for it means
        she is right there at the machine, and it stays until she puts it
        away: she asked for it open, so it is not for the ear to take away
        while she is reading."""
        self.closed = False
        self.held_open = True
        self.showing = True
        self.size = "little"
        self.size_by_hand = False

    def close(self):
        """She put it away: into the menu bar dot, with nothing left on screen.
        Not a standing choice — the next entry pops it up again, which is how
        talking brings it back."""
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
            mac_window.come_out_of_the_dock(window.native)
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


def panel_place(fallback):
    """Where the little panel sits: off the right edge of the screen, centred
    down it. Worked out from the screen as it is right now, so plugging in a
    monitor moves the panel with it."""
    screen_width, screen_height = screen_now(fallback)
    left = max(0, screen_width - PANEL_WIDTH - PANEL_MARGIN)
    top = max(0, (screen_height - PANEL_HEIGHT) // 2)
    return left, top


def shrink_to_panel(window, fallback):
    """Make the window the little panel on the right. Made small first and
    then moved — moved while still the width of the screen, the Mac would hold
    it inside the screen and put it straight back where it was."""
    left, top = panel_place(fallback)

    def shape():
        # Where she last dragged it wins over the usual spot on the right.
        if not mac_window.use_remembered_place(window.native):
            window.resize(PANEL_WIDTH, PANEL_HEIGHT)
            window.move(left, top)
    change_shape(window, shape, "the little panel, where you last left it "
                                f"(or on the right, at {left},{top})")


def grow_to_screen(window, fallback):
    """Make the window the big view: the main screen between the menu bar and
    the Dock (see mac_window.fill_screen)."""
    change_shape(window, lambda: mac_window.fill_screen(window.native),
                 "the big view, the whole screen")


def apply_size(window, size: str, fallback):
    """Put the window in one of the two sizes. Every show goes through here, so
    the window is never left in whatever shape it happened to be in last time."""
    if size == "big":
        grow_to_screen(window, fallback)
    else:
        shrink_to_panel(window, fallback)


def main_screen_size():
    """The main screen's size in points, read from macOS directly (not through
    pywebview, which would start its whole Mac side to answer). Returns
    (width, height) — a guess of 1280x800 when it can't say, which is only
    ever a fallback: every change of shape asks again (screen_now)."""
    try:
        import AppKit
        frame = AppKit.NSScreen.mainScreen().frame()
        width, height = int(frame.size.width), int(frame.size.height)
        log(f"the main screen is {width}x{height}")
        return width, height
    except Exception as exc:
        log(f"screen size not known ({exc!r}); working from 1280x800 until it answers")
        return 1280, 800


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
    to click, whether or not the window has a Dock icon. Clicking it opens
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
    """What the page may call: window.pywebview.api.close(), from Esc; and
    .bigger() / .smaller(), from the size button in the corner. The title bar's
    red button and Cmd-W reach close() through closed_by_hand in main. Only public methods are offered to the page,
    which is why the shared resizing step below is named with an underscore.

    close() and open() are what the menu bar dot drives too (see main), so
    there is one way of opening and putting away the window however she
    asked for it."""

    def __init__(self, popper: "Popper", screen: tuple):
        self._popper = popper
        self._window = None
        self._screen = screen       # the screen as measured at startup, as a fallback

    def close(self):
        self._popper.close()
        if self._window is not None:
            hide_quietly(self._window)
            log("put away from the page; the ear in the menu bar opens it again")

    def open(self):
        """Open it from wherever it was — away, or already up in either size.
        Little, because asking for it means she is right there."""
        self._popper.open_by_hand()
        if self._window is not None:
            apply_size(self._window, self._popper.size, self._screen)
            show_quietly(self._window)

    def bigger(self):
        """The size button: take the whole screen."""
        self._resize("big")

    def smaller(self):
        """The size button again: back to the little panel."""
        self._resize("little")

    def _resize(self, size: str):
        self._popper.resize_by_hand(size)
        if self._window is not None:
            apply_size(self._window, size, self._screen)


def watch(window, state_url: str, popper: Popper, menu_bar=None,
          width_hint: int = 1280, height_hint: int = 800):
    """Ask the ear for its picture a few times a second and show, hide or
    resize the window as Popper says. Ends the whole program when the ear has
    been unreachable for a while, so a stopped ear never leaves a window
    behind."""
    log("watching the ear")
    # In its own app the window keeps its Dock icon. Run as plain Python the
    # icon would only say "Python", so it is taken away.
    if mac_window.has_own_app():
        log("running as its own app, with an icon in the Dock")
    else:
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
                               "open": "asked for by name",
                               "shrink": "you are back at the keyboard"}[move])
        # Every appearance sets the size outright, so the window never comes
        # up in whatever shape it was left in: Popper has already settled
        # which, either from how long she has been away or from her own choice.
        if move in ("show", "open"):
            apply_size(window, popper.size, (width_hint, height_hint))
            show_quietly(window)
        elif move == "shrink":
            apply_size(window, "little", (width_hint, height_hint))
        elif move == "hide":
            hide_quietly(window)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or len(argv) > 2:
        print("usage: popup.py <the window address ear.py prints> "
              "[seconds away from the keyboard before it opens big]", file=sys.stderr)
        return 2
    page_url = argv[0]
    # How long away from the keyboard counts as "not at the computer". The ear
    # passes its --big-after through; run by hand it can be left off.
    big_after = BIG_AFTER_SECONDS
    if len(argv) == 2:
        try:
            big_after = float(argv[1])
        except ValueError:
            log(f"{argv[1]!r} isn't a number of seconds; sticking to "
                f"{BIG_AFTER_SECONDS:.0f} away before it opens big")
    log(f"away from the keyboard {big_after:.0f}s or more and it opens big, "
        f"otherwise little")
    state_url = page_url.replace("/?k=", "/state?k=", 1)
    # Say it started, before anything that could fail or hang, so the log
    # always shows whether this new pop-up ran at all.
    log(f"starting (python {sys.version.split()[0]}, {sys.executable})")
    import webview   # pywebview; imported here so the tests can use Popper without it
    log(f"pywebview {getattr(webview, '__version__', '?')} loaded")

    popper = Popper(big_after=big_after)
    width, height = main_screen_size()
    api = PageApi(popper, (width, height))
    # Starts as the little panel, which is where most shows land; the first
    # show sets the size outright either way (apply_size), so this is only
    # about what shape the hidden window is made in.
    left, top = panel_place((width, height))
    # An ordinary title bar, not draggable by its page (easy_drag off, so
    # selecting words in the box doesn't move the window), floating above
    # other windows, hidden until she speaks.
    window = webview.create_window("The ear", page_url, x=left, y=top,
                                   width=PANEL_WIDTH, height=PANEL_HEIGHT,
                                   frameless=False, easy_drag=False, on_top=True, hidden=True,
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
        # Cmd-W puts it away instead of quitting the whole pop-up: returning
        # False cancels the close, and the window goes into the menu bar dot,
        # exactly as Esc does.
        api.close()
        return False

    window.events.closing += closed_by_hand
    # The library runs the window on the main thread and `watch` beside it,
    # started only once the window exists.
    log("window made, hidden until you speak; handing over to pywebview")
    menu_bar.put_up()
    window.events.before_show += lambda: mac_window.behave_like_a_mac_window(window, popper, api)
    webview.start(watch, (window, state_url, popper, menu_bar, width, height))
    return 0


if __name__ == "__main__":
    sys.exit(main())

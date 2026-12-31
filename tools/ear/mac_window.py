"""What makes the ear's window an ordinary Mac window: its own icon in the
Dock, the red / yellow / green buttons doing what they do everywhere else,
and a place on the screen that it remembers.

Two halves, used at two different times:

  when installing   ear.py calls window_app_source and draw_icon to build
                    "Open The Ear" (~/Applications), the app the window runs as,
                    and window_app_source and icon_from_png to build
                    Exocortex.app, the desktop app (desktop.py)
  while running     popup.py calls has_own_app, behave_like_a_mac_window,
                    use_remembered_place, fill_screen and come_out_of_the_dock

Why the window needs an app of its own: the Mac names a Dock icon after the
app a program was started from, and a plain Python script counts as "Python".
So the app's main program has Python loaded inside it (window_app_source), and
the Mac sees one app with one name and one icon. The same app is the opener:
started with nothing to run, it asks the ear to open the window.

Every Mac step here says what went wrong in the log, and popup.py carries on
as a window without the extra when one fails. It touches popup.py's Popper
only through its open_by_hand / close, and never decides when to show.

Prompt that produced this: "how i can get it to be an app that i can like,
minimize desktop style"; yes to "a normal window: red, yellow and green
buttons that you can drag and resize, and that remembers its place" and to
"its own Dock icon: yellow shrinks it there, and a click brings it back".
"""
from __future__ import annotations

import json
import os
import pathlib
import plistlib
import subprocess
import sys
import sysconfig
import tempfile

# The line in the app's Info.plist that says the window can run inside it.
# Absent when the app could not be built that way and is only an opener.
HOLDS_WINDOW = "EarHoldsWindow"
PLACE_NAME = "ear-panel"       # what the Mac files the remembered place under


def log(message: str):
    print(f"pop-up: {message}", flush=True)


# ---- when installing --------------------------------------------------------

def python_library() -> str:
    """Find Python as a loadable library, which is what lets another program
    run it inside itself. Returns "" when this Python isn't built that way."""
    framework = sysconfig.get_config_var("PYTHONFRAMEWORK")
    if not framework:
        return ""
    library = pathlib.Path(sys.base_prefix) / framework
    return str(library) if library.exists() else ""


def window_app_source(launcher: str, python: str, library: str) -> str:
    """Write the C for the app's main program. Started with nothing after its
    name (pressed in the Dock or Finder) it becomes the opener script; started
    with a script to run, it runs it in Python without leaving this app.

    __PYVENV_LAUNCHER__ is how Python on a Mac is told which venv it belongs
    to; without it the window library would not be found."""
    quoted = [json.dumps(text, ensure_ascii=False) for text in (launcher, python, library)]
    return (
        "#include <dlfcn.h>\n#include <stdio.h>\n#include <stdlib.h>\n#include <unistd.h>\n"
        "int main(int count, char **arguments) {\n"
        "    if (count < 2) {\n"
        f"        execl(\"/bin/sh\", \"sh\", {quoted[0]}, (char *)0);\n"
        "        return 127;\n"
        "    }\n"
        f"    setenv(\"__PYVENV_LAUNCHER__\", {quoted[1]}, 1);\n"
        f"    void *python = dlopen({quoted[2]}, RTLD_NOW | RTLD_GLOBAL);\n"
        "    int (*run)(int, char **) = python ? (int (*)(int, char **))dlsym(python, \"Py_BytesMain\") : 0;\n"
        "    if (!run) { fprintf(stderr, \"%s\\n\", dlerror()); return 126; }\n"
        "    return run(count, arguments);\n"
        "}\n"
    )


def window_program(app_path: pathlib.Path) -> str:
    """Say which program the window should run as: the app's own when it can
    hold the window, else "" and the caller uses plain Python."""
    try:
        info = plistlib.loads((app_path / "Contents" / "Info.plist").read_bytes())
        program = app_path / "Contents" / "MacOS" / info["CFBundleExecutable"]
    except (OSError, KeyError, ValueError):
        return ""
    return str(program) if info.get(HOLDS_WINDOW) and os.access(program, os.X_OK) else ""


def program_works(program: str) -> str:
    """Try the built program for real: can it load the window library?
    Returns "" when it can, else what went wrong."""
    try:
        tried = subprocess.run([program, "-c", "import webview, AppKit"],
                               capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return repr(exc)
    return "" if tried.returncode == 0 else (tried.stderr.strip() or f"exit code {tried.returncode}")


def draw_icon(target: pathlib.Path) -> str:
    """Draw the Dock icon — the ear's dot, with rings of sound around it, on
    the night-time background — and save it as the Mac's .icns. Returns ""
    when it worked, else what went wrong; the app is fine without one."""
    try:
        import AppKit
        import Foundation

        def picture(pixels: int) -> bytes:
            """The icon at one size, as a PNG. Everything is a share of the width."""
            bitmap = AppKit.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
                None, pixels, pixels, 8, 4, True, False, AppKit.NSDeviceRGBColorSpace, 0, 0)
            AppKit.NSGraphicsContext.saveGraphicsState()
            AppKit.NSGraphicsContext.setCurrentContext_(
                AppKit.NSGraphicsContext.graphicsContextWithBitmapImageRep_(bitmap))
            colour = AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_
            tile = Foundation.NSMakeRect(pixels * 0.1, pixels * 0.1, pixels * 0.8, pixels * 0.8)
            colour(0.13, 0.10, 0.21, 1.0).setFill()
            AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                tile, pixels * 0.18, pixels * 0.18).fill()
            for radius, strength in ((0.30, 0.18), (0.22, 0.38), (0.13, 1.0)):
                colour(0.65, 0.55, 0.88, strength).setFill()
                AppKit.NSBezierPath.bezierPathWithOvalInRect_(Foundation.NSMakeRect(
                    pixels * (0.5 - radius), pixels * (0.5 - radius),
                    pixels * radius * 2, pixels * radius * 2)).fill()
            AppKit.NSGraphicsContext.restoreGraphicsState()
            return bytes(bitmap.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {}))

        with tempfile.TemporaryDirectory() as folder:
            # iconutil wants a folder of PNGs under these exact names.
            iconset = pathlib.Path(folder) / "ear.iconset"
            iconset.mkdir()
            for points in (16, 32, 128, 256, 512):
                (iconset / f"icon_{points}x{points}.png").write_bytes(picture(points))
                (iconset / f"icon_{points}x{points}@2x.png").write_bytes(picture(points * 2))
            made = subprocess.run(["iconutil", "-c", "icns", "-o", str(target), str(iconset)],
                                  capture_output=True, text=True)
        return "" if made.returncode == 0 else made.stderr.strip()
    except Exception as exc:
        return repr(exc)


def icon_from_png(picture: pathlib.Path, target: pathlib.Path) -> str:
    """Make a Mac .icns from one big square PNG (the site's own icon, for
    Exocortex.app): `sips` scales it to each size the Dock asks for, `iconutil`
    packs them. Returns "" when it worked, else what went wrong."""
    if not picture.exists():
        return f"no picture at {picture}"
    with tempfile.TemporaryDirectory() as folder:
        iconset = pathlib.Path(folder) / "app.iconset"
        iconset.mkdir()
        for points in (16, 32, 128, 256, 512):
            for scale, suffix in ((1, ""), (2, "@2x")):
                pixels = min(points * scale, 1024)
                made = subprocess.run(["sips", "-z", str(pixels), str(pixels), str(picture), "--out",
                                       str(iconset / f"icon_{points}x{points}{suffix}.png")],
                                      capture_output=True, text=True)
                if made.returncode != 0:
                    return made.stderr.strip() or "sips refused"
        made = subprocess.run(["iconutil", "-c", "icns", "-o", str(target), str(iconset)],
                              capture_output=True, text=True)
    return "" if made.returncode == 0 else made.stderr.strip()


# ---- while running ----------------------------------------------------------

def has_own_app() -> bool:
    """Whether this program is running as the ear's own app, and so has a Dock
    icon worth keeping, rather than as plain Python."""
    try:
        import AppKit
        return bool(AppKit.NSBundle.mainBundle().objectForInfoDictionaryKey_(HOLDS_WINDOW))
    except Exception:
        return False


def use_remembered_place(native) -> bool:
    """Put the window where she last dragged it, at the size she left it.
    False when she has never moved it. The Mac does the filing (its "frame
    autosave" names) and moves a place that is on an unplugged monitor back
    onto a screen that is there. Main thread only."""
    _placed_by_the_ear()
    return bool(native.setFrameUsingName_(PLACE_NAME))


def fill_screen(native):
    """Make the window the big view: everything between the menu bar and the
    Dock. A window with a title bar can't go under the menu bar — the Mac
    pushes it back down, and its bottom off the screen. Main thread only."""
    import AppKit
    _placed_by_the_ear()
    native.setFrame_display_(AppKit.NSScreen.mainScreen().visibleFrame(), True)


def come_out_of_the_dock(native):
    """Undo a minimize, if there is one, so a window about to be shown isn't
    left in the Dock. Main thread only."""
    if native.isMiniaturized():
        native.deminiaturize_(None)


_kept = []       # the Mac doesn't hold on to observers, so this list does


def _placed_by_the_ear():
    """The ear is about to move the window itself: her last drag is over, so
    what comes next isn't remembered as her choice."""
    for watcher in _kept:
        watcher.dragging = False


def behave_like_a_mac_window(window, popper, api):
    """Join the window to the Mac's own controls: remember where she drags it,
    keep Popper right when she minimizes or brings it back, and open it when
    its Dock icon is clicked. Called once the window exists."""
    from PyObjCTools import AppHelper

    def join():
        try:
            _join(window.native, popper, api)
            log("title bar buttons and the Dock are joined up")
        except Exception as exc:
            log(f"could not join the window to the Dock ({exc!r}); "
                f"the menu bar dot still opens and closes it")
    AppHelper.callAfter(join)


def _join(native, popper, api):
    import AppKit
    import objc

    class WindowWatcher(AppKit.NSObject):
        """Hears about the window from the Mac, on the main thread."""
        dragging = False

        # Remember where she puts it. "Will move" is only sent for a drag by
        # hand, so the ear's own placing of the window is never mistaken for
        # her choice. The big view isn't remembered: it is always the screen.
        def willMove_(self, _note):
            self.dragging = True

        def moved_(self, _note):
            if self.dragging:
                self.remember()

        def resized_(self, _note):
            self.remember()

        @objc.python_method
        def remember(self):
            if popper.size == "little" and not native.isMiniaturized():
                native.saveFrameUsingName_(PLACE_NAME)

        # Minimized counts as put away by hand, the same as closing: the
        # difference is only that the Dock holds it.
        def minimized_(self, _note):
            popper.close()
            log("minimized into the Dock")

        # Brought back by hand counts as opened by hand, in the size it was.
        # When Popper is the one showing it, `showing` is already true.
        def restored_(self, _note):
            if not popper.showing:
                size = popper.size
                popper.open_by_hand()
                popper.size = size
                log("brought back from the Dock")

    watcher = WindowWatcher.alloc().init()
    _kept.append(watcher)
    centre = AppKit.NSNotificationCenter.defaultCenter()
    for selector, name in (("willMove:", AppKit.NSWindowWillMoveNotification),
                           ("moved:", AppKit.NSWindowDidMoveNotification),
                           ("resized:", AppKit.NSWindowDidEndLiveResizeNotification),
                           ("minimized:", AppKit.NSWindowDidMiniaturizeNotification),
                           ("restored:", AppKit.NSWindowDidDeminiaturizeNotification)):
        centre.addObserver_selector_name_object_(watcher, selector, name, native)

    def applicationShouldHandleReopen_hasVisibleWindows_(_self, _app, _visible):
        """The Dock icon was clicked, or the app opened again from Finder."""
        if native.isMiniaturized():
            native.deminiaturize_(None)
        elif popper.showing:
            popper.held_open = True       # she reached for it: don't tidy it away
            native.makeKeyAndOrderFront_(None)
        else:
            api.open()
        return False

    def applicationShouldTerminate_(_self, _app):
        """Quit puts the window away, since the ear is still listening. Logging
        out or shutting down says why it is asking, and is let through:
        refusing would stop the Mac from shutting down."""
        event = AppKit.NSAppleEventManager.sharedAppleEventManager().currentAppleEvent()
        why = event.attributeDescriptorForKeyword_(int.from_bytes(b"why?", "big")) if event else None
        if why is not None:
            return AppKit.NSTerminateNow
        api.close()
        return AppKit.NSTerminateCancel

    # The window library owns the app's delegate, so these are added to its
    # class instead of replacing it. Setting it again makes the Mac look afresh
    # at which questions the delegate can answer.
    app = AppKit.NSApplication.sharedApplication()
    delegate = app.delegate()
    objc.classAddMethods(type(delegate), [
        objc.selector(applicationShouldHandleReopen_hasVisibleWindows_, signature=b"Z@:@Z"),
        objc.selector(applicationShouldTerminate_, signature=b"Q@:@")])
    app.setDelegate_(None)
    app.setDelegate_(delegate)

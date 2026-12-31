#!/usr/bin/env python3
"""The Exocortex as a desktop app: one window of its own, with its own icon in
the Dock (on the Mac) or the app grid (on Linux), signed in once and
remembered, which the ear opens pages into.

What it is:

  the window   one pywebview window titled "Exocortex", opened at the server's
               front page. Private mode is OFF, which is the whole point:
               pywebview's default wipes the app's cookies every time a window
               is made, and the cookie is the login. The server keeps that
               login for 90 days and refreshes it on every visit, so signing
               in once holds for as long as she keeps using it. Closing the
               window quits the app, which gives its memory back.
  its door     a small address on this machine only, 127.0.0.1:8770, guarded by
               a key in ~/.local/share/exo-desktop/key. POST /open with a page
               (a path such as "/observatory") loads it into the one window and
               brings the window forward; POST /focus only brings it forward.
               Nothing but a path starting with "/" is ever opened, and always
               on her own server: the address of the server comes from how the
               app was started, never from what is sent to the door.
  next         a page the ear asked for while the app wasn't running: the ear
               writes it to ~/.local/share/exo-desktop/next and starts the app,
               which opens that page instead of the front page and deletes it.
  one copy     a second start finds the door answering, hands over (the page
               from `next`, or just "come forward") and exits.

Everything it does is written to ~/.local/share/exo-desktop/desktop.log, and a
Mac step that fails says so there and carries on without it.

Who starts it:
  Mac     ~/Applications/Exocortex.app, built by `ear.py --install` (the app's
          own program runs this file with Python loaded inside it, which is
          what gives it a Dock icon that says Exocortex; mac_window.py)
  Linux   ~/.local/share/applications/exocortex.desktop, written by
          `python3 desktop.py --install --url https://…`, which also makes
          tools/ear/desktop-venv (pywebview on the system's GTK WebKit)
  the ear ear.py's open_on_screen, when she asks to see something

It must run on Python 3.9 (the Mac's), so no 3.10-only syntax at runtime.

Prompt that produced this (technical part): "exocortex APP baby it should open
a desktop app program like the ear"; one window, reused; Mac and Linux both.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PORT = 8770                      # the door; 8765-8769 are the ear's and the hearing's
TITLE = "Exocortex"
PLACE_NAME = "exocortex-window"  # what the Mac files the window's remembered place under
LINUX_NAME = "exocortex"         # the program name GNOME matches the window to its icon by
BODY_LIMIT = 4096
HERE = pathlib.Path(__file__).resolve().parent
ICON = HERE.parent.parent / "frontend" / "public" / "icon-512.png"
PYWEBVIEW = "pywebview==6.2.1"   # the same version as the Mac's


# ---- where it keeps things ---------------------------------------------------

def home_dir() -> pathlib.Path:
    """The app's own folder: its key, its log, the pending page, its settings
    and (on Linux) the signed-in browser data."""
    path = pathlib.Path(os.environ.get("EXO_DESKTOP_HOME") or "~/.local/share/exo-desktop").expanduser()
    path.mkdir(parents=True, exist_ok=True)
    return path


def log(message: str):
    """Write one line to desktop.log, and to the terminal when run by hand."""
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] desktop: {message}"
    try:
        with open(home_dir() / "desktop.log", "a") as file:
            file.write(line + "\n")
    except OSError:
        pass
    if sys.stdout.isatty():
        print(line, flush=True)


def ensure_key(home: pathlib.Path) -> str:
    """The door's key: made once, readable by her user only."""
    key_file = home / "key"
    try:
        key = key_file.read_text().strip()
        if key:
            return key
    except OSError:
        pass
    key = secrets.token_urlsafe(24)
    descriptor = os.open(str(key_file), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as file:
        file.write(key)
    return key


def is_page(path) -> bool:
    """Whether something sent is a page on her own server: a path, starting
    with "/". The same rule as the ear's open_on_screen."""
    return isinstance(path, str) and path.startswith("/") and "\n" not in path and "\r" not in path


def write_pending(path: str, home: pathlib.Path | None = None) -> bool:
    """Leave a page for the app to open when it starts (the ear does this
    when the app isn't running yet)."""
    if not is_page(path):
        return False
    ((home or home_dir()) / "next").write_text(path)
    return True


def take_pending(home: pathlib.Path) -> str:
    """The page left for this start, if there is one; used once, then gone."""
    pending = home / "next"
    try:
        path = pending.read_text().strip()
    except OSError:
        return ""
    pending.unlink(missing_ok=True)
    return path if is_page(path) else ""


# ---- knocking on a running copy's door ------------------------------------------

def knock(what: str, path: str = "", port: int = PORT, home: pathlib.Path | None = None,
          timeout: float = 2.0) -> bool:
    """Ask the running app to open a page ("open") or come forward ("focus").
    True when it answered yes. No key on disk means it has never run, so there
    is nobody to ask."""
    try:
        key = ((home or home_dir()) / "key").read_text().strip()
    except OSError:
        return False
    body = json.dumps({"path": path} if what == "open" else {}).encode()
    request = urllib.request.Request(f"http://127.0.0.1:{port}/{what}?k={key}", data=body,
                                     headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


# ---- the one window --------------------------------------------------------------

class Desktop:
    """The one window and what can be asked of it. Holds the server's address,
    given at start, so every page opened is on her own server whatever the
    door is sent. `window` is pywebview's; the tests hand in their own."""

    def __init__(self, server_url: str, window=None):
        self.server_url = server_url.rstrip("/")
        self.window = window

    def address_for(self, path: str) -> str:
        return self.server_url + path

    def open_path(self, path: str) -> bool:
        """Load one page into the window and bring it forward. Only a path."""
        if not is_page(path) or self.window is None:
            return False
        address = self.address_for(path)
        log(f"opening {address}")
        self.window.load_url(address)
        self.bring_forward()
        return True

    def bring_forward(self):
        """Bring the window to the front and give it the keyboard — she asked to
        see it. On the Mac: undo a minimize, then make it the key window of the
        active app. Elsewhere pywebview's own restore and show."""
        window = self.window
        if window is None:
            return
        if sys.platform == "darwin" and getattr(window, "native", None) is not None:
            try:
                import AppKit
                from PyObjCTools import AppHelper
            except ImportError as exc:
                log(f"no AppKit ({exc}); bringing it forward the plain way")
            else:
                def forward():
                    try:
                        native = window.native
                        if native.isMiniaturized():
                            native.deminiaturize_(None)
                        native.makeKeyAndOrderFront_(None)
                        AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
                        log("brought forward")
                    except Exception as exc:
                        log(f"couldn't bring it forward the Mac way ({exc!r}); trying the plain way")
                        window.show()
                AppHelper.callAfter(forward)
                return
        try:
            window.restore()
            window.show()
            log("brought forward")
        except Exception as exc:
            log(f"couldn't bring the window forward ({exc!r})")


# ---- its door --------------------------------------------------------------------

def make_door(desktop: Desktop, key: str, port: int = PORT) -> ThreadingHTTPServer:
    """The door on 127.0.0.1: POST /open {path} and POST /focus, each with the
    key as ?k=. Raises OSError when the port is taken."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):     # the app's log says what matters
            pass

        def _send(self, status: int, body: bytes):
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _allowed(self, query) -> bool:
            # Refuse anything that isn't her own machine with the key. The key
            # stops a website in some browser from pressing this door; the Host
            # check stops a hostile name pointed at 127.0.0.1.
            host = (self.headers.get("Host") or "").split(":")[0]
            given = (query.get("k") or [""])[0]
            return host in ("127.0.0.1", "localhost") and secrets.compare_digest(given, key)

        def _body(self):
            # The JSON body: {} when there is none, None when it is too big or
            # isn't a JSON object.
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return None
            if length <= 0:
                return {}
            if length > BODY_LIMIT:
                return None
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return None
            return payload if isinstance(payload, dict) else None

        def do_POST(self):
            url = urlparse(self.path)
            if not self._allowed(parse_qs(url.query)):
                return self._send(403, b'{"ok": false, "error": "forbidden"}')
            payload = self._body()
            if payload is None:
                self.close_connection = True
                return self._send(400, b'{"ok": false, "error": "bad body"}')
            if url.path == "/focus":
                desktop.bring_forward()
                return self._send(200, b'{"ok": true}')
            if url.path == "/open":
                path = payload.get("path")
                if not is_page(path):
                    log(f"refused to open {str(path)[:80]!r}: only a page on your own server")
                    return self._send(400, b'{"ok": false, "error": "only a path starting with /"}')
                desktop.open_path(path)
                return self._send(200, b'{"ok": true}')
            self._send(404, b'{"ok": false, "error": "not found"}')

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def open_door(desktop: Desktop, home: pathlib.Path, port: int):
    """Start the door on a thread of its own. Without it the app still works;
    the ear then can't send pages into it, and says so in its own log."""
    try:
        door = make_door(desktop, ensure_key(home), port)
    except OSError as exc:
        log(f"the door on 127.0.0.1:{port} couldn't open ({exc}); the ear can't send pages here")
        return None
    threading.Thread(target=door.serve_forever, daemon=True).start()
    log(f"the door is open on 127.0.0.1:{port}")
    return door


# ---- Mac-only parts of the window -------------------------------------------------

def mac_window_parts(window, desktop: Desktop, home: pathlib.Path):
    """On the Mac: remember where she puts the window, and bring it forward
    when its Dock icon is clicked (or the app is opened again) while it runs.
    Called once the window exists; every step logs, and a failure leaves an
    ordinary window."""
    try:
        from PyObjCTools import AppHelper
    except ImportError as exc:
        log(f"no PyObjC ({exc}); the window won't remember its place")
        return

    def join():
        # Remember where she puts it: the Mac's own "frame autosave". Put back
        # where it was last, then saved again every time she moves or resizes it.
        try:
            native = window.native
            native.setFrameUsingName_(PLACE_NAME)
            native.setFrameAutosaveName_(PLACE_NAME)
            log("the window remembers its place")
        except Exception as exc:
            log(f"the window won't remember its place ({exc!r})")
        # The Dock icon clicked while it runs: come forward, with a page the ear
        # left if there is one. pywebview owns the app's delegate, so the answer
        # is added to its class (the same way as mac_window._join).
        try:
            import AppKit
            import objc

            def applicationShouldHandleReopen_hasVisibleWindows_(_self, _app, _visible):
                pending = take_pending(home)
                if pending:
                    desktop.open_path(pending)
                else:
                    desktop.bring_forward()
                return False

            app = AppKit.NSApplication.sharedApplication()
            delegate = app.delegate()
            objc.classAddMethods(type(delegate), [
                objc.selector(applicationShouldHandleReopen_hasVisibleWindows_, signature=b"Z@:@Z")])
            app.setDelegate_(None)
            app.setDelegate_(delegate)
            log("a click on the Dock icon brings it forward")
        except Exception as exc:
            log(f"a click on the Dock icon won't bring it forward ({exc!r})")
    AppHelper.callAfter(join)


# ---- running it ------------------------------------------------------------------

def server_url_from(args, home: pathlib.Path) -> str:
    """The server's address: --url, else the one saved at install."""
    if args.url:
        return args.url
    try:
        return str(json.loads((home / "settings.json").read_text()).get("url") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def _version_of(package: str) -> str:
    try:
        from importlib.metadata import version
        return version(package)
    except Exception:
        return "?"


def run(args, webview=None) -> int:
    """Start the app, or hand over to the copy already running."""
    home = home_dir()
    pending = take_pending(home)
    # One copy only: if the door answers, the running copy takes the page (or
    # just comes forward) and this one leaves.
    if knock("open" if pending else "focus", pending, args.port, home):
        log(f"already running; handed it {pending or 'a come-forward'} and left")
        return 0
    server_url = server_url_from(args, home)
    if not server_url.startswith(("https://", "http://")):
        log("no server address: start it with --url https://… (or reinstall)")
        print("desktop.py needs --url https://… (the exocortex's address)", file=sys.stderr)
        return 2
    if not server_url.startswith("https://"):
        log(f"{server_url} isn't https: the login cookie is https-only, so signing in won't hold")
    first = pending or "/"
    log(f"starting (python {sys.version.split()[0]}) at {server_url}{first}")

    # On Linux, name the program before GTK starts, so GNOME matches the window
    # to exocortex.desktop and shows its icon rather than a generic one.
    if sys.platform.startswith("linux"):
        try:
            from gi.repository import GLib
            GLib.set_prgname(LINUX_NAME)
        except Exception as exc:
            log(f"couldn't name the program for the app grid ({exc!r}); its icon may be generic")
    if webview is None:
        import webview
    log(f"pywebview {_version_of('pywebview')} loaded")
    desktop = Desktop(server_url)
    window = webview.create_window(TITLE, desktop.address_for(first), width=1180, height=820,
                                   min_size=(480, 400), resizable=True, background_color="#14101e")
    desktop.window = window
    if sys.platform == "darwin":
        window.events.before_show += lambda: mac_window_parts(window, desktop, home)

    def started():
        open_door(desktop, home, args.port)

    # Private mode off and a storage folder of its own: this is what keeps her
    # signed in. On the Mac the store is the app's own (Exocortex.app has a
    # bundle id of its own for exactly this); on Linux it is this folder.
    webview.start(started, private_mode=False, storage_path=str(home / "web"))
    log("the window was closed; the app has quit")
    return 0


# ---- installing on Linux ---------------------------------------------------------

def desktop_entry(python: str, script: str, icon: str) -> str:
    """The app grid's description of the app (a freedesktop .desktop file)."""
    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        f"Name={TITLE}",
        "Comment=Your exocortex, in a window of its own",
        f"Exec={python} {script}",
        f"Icon={icon}",
        "Terminal=false",
        "Categories=Utility;",
        f"StartupWMClass={LINUX_NAME}",
        "StartupNotify=true",
    ]) + "\n"


def linux_paths():
    applications = pathlib.Path(os.environ.get("XDG_DATA_HOME") or "~/.local/share").expanduser() / "applications"
    return applications / f"{LINUX_NAME}.desktop", HERE / "desktop-venv"


def install_linux(args) -> int:
    """Make the venv, check it can make a GTK window, write the app grid entry
    and the settings. A bare reinstall keeps the address it already has."""
    home = home_dir()
    entry_path, venv = linux_paths()
    url = server_url_from(args, home)
    if not url.startswith("https://"):
        print("--install needs --url https://… (the exocortex's https address: the login cookie "
              "only travels over https)", file=sys.stderr)
        return 2
    if not args.url:
        print(f"using the address the installed app already has: {url}")
    if not (venv / "bin" / "python3").exists():
        print(f"making {venv} (with the system's packages, for its GTK and WebKit)")
        made = subprocess.run([sys.executable, "-m", "venv", "--system-site-packages", str(venv)])
        if made.returncode != 0:
            print("couldn't make the venv (on Ubuntu: sudo apt install python3-venv)", file=sys.stderr)
            return 1
    python = str(venv / "bin" / "python3")
    print(f"installing {PYWEBVIEW}")
    if subprocess.run([python, "-m", "pip", "install", "-q", PYWEBVIEW]).returncode != 0:
        print("pip couldn't install pywebview", file=sys.stderr)
        return 1
    tried = subprocess.run([python, "-c", "import webview.platforms.gtk"], capture_output=True, text=True)
    if tried.returncode != 0:
        print("pywebview can't reach GTK and WebKit here (on Ubuntu: sudo apt install "
              "gir1.2-webkit2-4.1):\n" + tried.stderr.strip()[-800:], file=sys.stderr)
        return 1
    icon = home / "exocortex.png"
    if ICON.exists():
        shutil.copyfile(ICON, icon)
    else:
        print(f"  (no icon at {ICON}; the app grid shows a generic one)", file=sys.stderr)
    (home / "settings.json").write_text(json.dumps({"url": url}) + "\n")
    entry_path.parent.mkdir(parents=True, exist_ok=True)
    entry_path.write_text(desktop_entry(python, str(pathlib.Path(__file__).resolve()), str(icon)))
    print(f"Exocortex is installed: open it from the app grid (search \"Exocortex\").\n"
          f"  its entry:        {entry_path}\n"
          f"  what it is doing: tail -f {home / 'desktop.log'}\n"
          f"  remove it:        python3 {pathlib.Path(__file__).resolve()} --uninstall")
    return 0


def uninstall_linux() -> int:
    """Take it out of the app grid and forget its address. The sign-in data and
    the venv stay, so a reinstall is signed in already."""
    home = home_dir()
    entry_path, venv = linux_paths()
    entry_path.unlink(missing_ok=True)
    (home / "settings.json").unlink(missing_ok=True)
    (home / "exocortex.png").unlink(missing_ok=True)
    print(f"Exocortex is out of the app grid. Left in place: {venv} and the sign-in in {home / 'web'}.")
    return 0


def main(argv=None, webview=None) -> int:
    parser = argparse.ArgumentParser(description="The Exocortex in a desktop window of its own.")
    parser.add_argument("--url", default=os.environ.get("EXO_DESKTOP_URL", ""),
                        help="the exocortex's https address (saved at --install on Linux)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("EXO_DESKTOP_PORT", PORT)),
                        help=f"the app's door on this machine (default {PORT})")
    parser.add_argument("--install", action="store_true", help="Linux: put it in the app grid")
    parser.add_argument("--uninstall", action="store_true", help="Linux: take it out of the app grid")
    args = parser.parse_args(argv)
    if args.install or args.uninstall:
        if sys.platform == "darwin":
            print("On the Mac, Exocortex.app is built by the ear's own install: "
                  "./venv/bin/python3 ear.py --install (and removed by --uninstall).")
            return 0
        return install_linux(args) if args.install else uninstall_linux()
    return run(args, webview)


if __name__ == "__main__":
    sys.exit(main())

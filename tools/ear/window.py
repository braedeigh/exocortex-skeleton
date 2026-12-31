"""The ear's window — a page on the listening machine that shows what the
ear is doing right now: its state, the entry being spoken (which she can
edit here), the words as they arrive, what the ear says back, and for every
finished entry whether it is in the journal yet.

It is a web page served by the ear itself, on this machine only
(http://127.0.0.1:8765), so it needs no app, no account and no network:
popup.py shows it full screen, or the ear opens it in the browser. It touches

  ear.py        builds one Window in listen(), tells it about every change
                (set_state, set_draft, set_live, set_speaking, set_aloud, set_level,
                set_mode, set_notices, add_entry, update_entry) and reads what was pressed or typed
                in the page from its own `actions` queue
  window.html   the page itself — one file, no build step, read at start

How the page stays live: this is "server-sent events". The page opens one
long-lived request (/events) and the ear writes a line down it every time
something changes. Each line is the WHOLE picture (state, draft, the recent
entries), not a change to apply, so a page that connects late or reconnects
is right at once and there is no way for it to drift out of step.

Her voice's loudness is the one thing that is not in the picture: about ten
times a second while she talks, the ear sends the newest few levels
(set_level), and they go down the same /events request as a NAMED event,
"event: level", which the page draws as a soft wave behind the cards. Each
open page keeps only the newest level, in a slot of its own, never in the
queue of pictures: a page that reads slowly (a hidden pop-up's browser
does) would otherwise fill that queue with levels and be dropped.

Four doors, all refused without the key in the address:
  GET  /            the page
  GET  /events      the live picture, pushed on every change, and the
                    `level` events between
  GET  /state       the same picture once, as JSON (what the tests read)
  POST /do/<action> something done in the page, with an optional JSON body:
                    send {text, seen, id}  close the entry (with her last edit)
                    edit {text, seen, id}  her typing in the draft box; the id
                                        comes back as draft.edit_id once applied
                    hold                she is in the box: don't save yet
                    pause, resume       stop and start recording
                    aloud-on, aloud-off read replies out loud, or don't
                    open-notice {key, url}  open a waiting session in her browser
                    notices-quiet-on, -off  the notices' Silence switch
                    The ear gets (action, body) and does it on its own loop.

Prompt that produced this (technical part): "a UI specifically for this ...
pull up something on my computer and show me the transcription as i speak
and whether or not i've sent it into the journal"; "ability to modify the
text as it's going in from my laptop, and backspace words".
"""
from __future__ import annotations

import json
import pathlib
import secrets
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PAGE = pathlib.Path(__file__).resolve().parent / "window.html"
ACTIONS = ("send", "edit", "hold", "pause", "resume", "aloud-on", "aloud-off", "delete",
           "open-window", "open-notice", "notices-quiet-on", "notices-quiet-off")
BODY_LIMIT = 64 * 1024      # an entry is words, not a file
ENTRIES_SHOWN = 40          # the page is today's talk, not the archive
KEEPALIVE_SECONDS = 15.0    # a comment line this often keeps an idle stream open
PICTURES_HELD = 200         # pictures a page may fall behind by before it is dropped


class Watcher:
    """One open page, as the server sees it: the pictures it hasn't been
    sent yet, in order (at most PICTURES_HELD; more means the page has
    stopped reading), and the newest voice level, alone in a slot of its own,
    so levels can come as often as they like and never pile up."""

    def __init__(self):
        self._ready = threading.Condition()
        self._pictures: deque = deque()
        self._level = None

    def put_picture(self, snapshot: str) -> bool:
        """Queue a picture; False when the page is too far behind to keep."""
        with self._ready:
            if len(self._pictures) >= PICTURES_HELD:
                return False
            self._pictures.append(snapshot)
            self._ready.notify()
            return True

    def put_level(self, level: str):
        """Replace the waiting level with this newer one."""
        with self._ready:
            self._level = level
            self._ready.notify()

    def next(self, timeout: float):
        """What to send next: ("picture", json), ("level", json), or None
        after `timeout` seconds of nothing. Pictures go first."""
        with self._ready:
            self._ready.wait_for(lambda: self._pictures or self._level is not None, timeout)
            if self._pictures:
                return "picture", self._pictures.popleft()
            if self._level is not None:
                level, self._level = self._level, None
                return "level", level
            return None


class Window:
    """The picture the page shows, and the little server that shows it.
    Every setter changes the picture and pushes it to each open page."""

    def __init__(self, on_action, port: int = 8765, device: str = "", dry_run: bool = False,
                 key: str | None = None):
        self.on_action = on_action
        # The key in the page's address. ear.py passes the one it keeps on
        # disk, so the address survives a restart; without one it is new.
        self.key = key or secrets.token_urlsafe(16)
        self._lock = threading.Lock()
        self._watchers: list = []       # one Watcher per open page
        self._next_entry = 1
        self._picture = {
            "state": "listening", "device": device, "dry_run": dry_run,
            "draft": {"text": "", "saves_at": None, "parts": 0, "live": "", "edit_id": None}, "entries": [],
            "speaking": None, "aloud": True,
            # The conversation the ear is in other than journaling ("hi
            # house"), or None: {kind, label, open, listening_until}.
            "mode": None,
            # Counts how many times something has asked for the window to be
            # opened. The pop-up watches it rather than being told directly:
            # it is another process, and this is the picture it already reads
            # a few times a second. A count, not a flag, so two asks in a row
            # are two asks (see Popper.feed).
            "open_window": 0,
            # The sessions waiting on her (ear_notices.py), each the
            # server's notice {key, conv, title, kind, about, url} marked
            # `heard` once she has heard or clicked it.
            "notices": [],
            # Whether notices may chime and be read out now (Spark's hour,
            # Silence off), and whether the Silence switch is on (which also
            # stops a new notice popping the window, popup.py).
            "notices_sounding": False, "notices_quiet": False,
            # The sessions working now or lately, one dot each (the server's
            # notices.active): {conv, title, room, state, url}.
            "sessions": [],
        }
        self._server = self._bind(port)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}/?k={self.key}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def _bind(self, port: int, wait_seconds: float = 8.0):
        # Take the usual port so the address is the same every run. A restart
        # starts the new ear before the old one has let go of it, so the usual
        # port is briefly busy and asking once lost it for that whole run —
        # the address drifted to a random port, and a page open at the usual
        # one sat there dead, looking like the ear had crashed. So wait for it
        # to come free, and only then settle for any free port (0 asks for
        # one) — saying so, because the address is no longer the usual one.
        handler = _handler_for(self)
        deadline = time.monotonic() + wait_seconds
        while True:
            try:
                return ThreadingHTTPServer(("127.0.0.1", port), handler)
            except OSError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.25)
        print(f"window: port {port} is still taken after {int(wait_seconds)}s "
              f"(an older ear may still be running); using another port this run", flush=True)
        return ThreadingHTTPServer(("127.0.0.1", 0), handler)

    def close(self):
        self._server.shutdown()
        self._server.server_close()

    # --- what the ear tells it ---------------------------------------------

    def set_state(self, state: str):
        self._change(lambda picture: picture.update(state=state))

    def set_draft(self, text: str, saves_at: float | None, parts: int = 0, live: str | None = None,
                  edit_id=None):
        """The entry being spoken. `saves_at` is the clock time (seconds
        since 1970) at which a minute of quiet will save it on its own;
        `parts` is how many pieces the draft holds (see Draft.parts), which
        the page sends back with an edit. `live=""` clears the live words in
        the same picture, for when an utterance's final words land: the page
        then sees one change, not the words vanishing and coming back.
        `edit_id` is the id the page sent with an edit, echoed once it is in
        the draft, so the page knows a picture already includes her typing."""
        def update(picture):
            picture["draft"].update(text=text, saves_at=saves_at, parts=parts)
            if live is not None:
                picture["draft"]["live"] = live
            if edit_id is not None:
                picture["draft"]["edit_id"] = edit_id
        self._change(update)

    def set_live(self, words: str):
        """The words of the utterance still being spoken, as far as they are
        settled (see ear.LiveWords). Empty once its final transcript lands."""
        if self._picture["draft"]["live"] != words:
            self._change(lambda picture: picture["draft"].update(live=words))

    def set_speaking(self, speaking: dict):
        """What the ear is saying now: {n (the entry it answers, or None),
        text, started_at (seconds since 1970), words_per_minute, aloud}.
        The page plays the words from started_at at that pace, so a page
        that opens late joins in the middle."""
        self._change(lambda picture: picture.update(speaking=speaking))

    def set_mode(self, mode: dict | None):
        """Which conversation the ear is in: None while journaling, else
        {kind, label, open (an entry is gathering for it), listening_until
        (seconds since 1970 the after-reply listening ends, or None)}. The
        page says "Talking to the house" so she knows her words aren't
        going to the journal."""
        self._change(lambda picture: picture.update(mode=mode))

    def set_notices(self, notices: list, sounding: bool = False, quiet: bool = False):
        """The sessions waiting on her, as the ear has them now, and whether
        they may make a sound now (`sounding`) or are silenced by hand."""
        self._change(lambda picture: picture.update(notices=list(notices), notices_sounding=sounding,
                                                    notices_quiet=quiet))

    def set_sessions(self, sessions: list):
        """The active sessions' dots, as the server last sent them."""
        self._change(lambda picture: picture.update(sessions=list(sessions)))

    def set_aloud(self, aloud: bool):
        """The 'Read replies aloud' switch, as the ear has it now."""
        self._change(lambda picture: picture.update(aloud=aloud))

    def set_level(self, levels: list):
        """Her voice's loudness just now, each 0..1, oldest first: sent to
        every open page as a `level` event, never into the picture."""
        level = json.dumps({"levels": levels, "at": time.time()})
        with self._lock:
            watchers = list(self._watchers)
        for watcher in watchers:
            watcher.put_level(level)

    def add_entry(self, **fields) -> int:
        """A finished entry or command joins the list; returns its number,
        which update_entry takes to change it later."""
        with self._lock:
            number = self._next_entry
            self._next_entry += 1
        entry = {"at": time.time(), "status": "sending", "awaiting": False, "reply": "", **fields, "n": number}

        def add(picture):
            picture["entries"] = (picture["entries"] + [entry])[-ENTRIES_SHOWN:]
        self._change(add)
        return number

    def ask_to_open(self):
        """Ask the pop-up to put the window up, full screen. What the opener
        app presses (see open_the_ear_app in ear.py), for when the window has
        been closed and she wants it back without talking."""
        def ask(picture):
            picture["open_window"] = int(picture.get("open_window") or 0) + 1
        self._change(ask)

    def entry(self, number: int) -> dict | None:
        """One entry from the list, copied. The ear reads it to find the
        journal card an entry became, which is what a delete needs."""
        with self._lock:
            for entry in self._picture["entries"]:
                if entry["n"] == number:
                    return dict(entry)
        return None

    def remove_entry(self, number: int):
        """Take an entry out of the list — it is no longer in the journal."""
        def remove(picture):
            picture["entries"] = [e for e in picture["entries"] if e["n"] != number]
        self._change(remove)

    def update_entry(self, number: int, **fields):
        def update(picture):
            for entry in picture["entries"]:
                if entry["n"] == number:
                    entry.update(fields)
        self._change(update)

    def settle_waiting(self):
        """Every entry that was kept on this machine has now gone through:
        the ear calls this once its spool file is empty again."""
        def settle(picture):
            for entry in picture["entries"]:
                if entry["status"] == "waiting":
                    entry["status"] = "sent"
        self._change(settle)

    # --- pushing the picture -------------------------------------------------

    def picture(self) -> str:
        with self._lock:
            return json.dumps(self._picture)

    def _change(self, edit):
        # Change the picture, then hand the whole new picture to every open
        # page. A page whose queue is full has stopped reading; it is dropped
        # and will get the picture afresh when it reconnects.
        with self._lock:
            edit(self._picture)
            snapshot = json.dumps(self._picture)
            watchers = list(self._watchers)
        for watcher in watchers:
            if not watcher.put_picture(snapshot):
                self._unwatch(watcher)

    def watched(self) -> bool:
        """Whether any page is open on the ear right now."""
        with self._lock:
            return bool(self._watchers)

    def _watch(self):
        watcher = Watcher()
        with self._lock:
            self._watchers.append(watcher)
        return watcher

    def _unwatch(self, watcher):
        with self._lock:
            if watcher in self._watchers:
                self._watchers.remove(watcher)


def _handler_for(window: Window):
    """The request handler, closed over the one Window it serves."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):     # the terminal is the ear's log, not the page's
            pass

        def _allowed(self, query) -> bool:
            # Refuse anything that isn't the ear's own page. The key stops
            # another website open in the same browser from pressing the
            # buttons or reading the transcript; the Host check stops a
            # hostile domain that has been pointed at 127.0.0.1.
            host = (self.headers.get("Host") or "").split(":")[0]
            given = (query.get("k") or [""])[0]
            return host in ("127.0.0.1", "localhost") and secrets.compare_digest(given, window.key)

        def _send(self, status: int, body: bytes, content_type: str):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            url = urlparse(self.path)
            if not self._allowed(parse_qs(url.query)):
                return self._send(403, b"forbidden", "text/plain")
            if url.path == "/":
                return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            if url.path == "/state":
                return self._send(200, window.picture().encode(), "application/json")
            if url.path == "/events":
                return self._stream()
            self._send(404, b"not found", "text/plain")

        def do_POST(self):
            url = urlparse(self.path)
            if not self._allowed(parse_qs(url.query)):
                return self._send(403, b"forbidden", "text/plain")
            action = url.path.removeprefix("/do/")
            if action not in ACTIONS:
                return self._send(404, b"not found", "text/plain")
            payload = self._body()
            if payload is None:
                self.close_connection = True      # what's left of the body is never read
                return self._send(400, b"bad body", "text/plain")
            window.on_action((action, payload))
            self._send(200, b'{"ok": true}', "application/json")

        def _body(self):
            # Read the button's JSON body: {} when there is none, None when it
            # is too big or isn't a JSON object (the request is then refused).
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

        def _stream(self):
            # Server-sent events: the picture now, then again on every
            # change, down one request that stays open until the page goes.
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            watcher = window._watch()
            try:
                self.wfile.write(f"data: {window.picture()}\n\n".encode())
                self.wfile.flush()
                while True:
                    waiting = watcher.next(timeout=KEEPALIVE_SECONDS)
                    if waiting is None:
                        self.wfile.write(b": still here\n\n")
                    elif waiting[0] == "level":
                        self.wfile.write(f"event: level\ndata: {waiting[1]}\n\n".encode())
                    else:
                        self.wfile.write(f"data: {waiting[1]}\n\n".encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                window._unwatch(watcher)

    return Handler

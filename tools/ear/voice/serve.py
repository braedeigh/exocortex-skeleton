#!/usr/bin/env python3
"""The Keeper's voice, as a small server on this Mac: send it words, get
back a wav of them in the Keeper's voice.

ear.py starts this beside itself (with the voice venv's python, only when
that venv and keeper.wav exist) and asks it for every Keeper reply. It runs
on 127.0.0.1 only, so nothing leaves the machine, and it is a separate
process because the voice library needs Python 3.11+ and the ear's venv is
3.9. Three doors:

  GET  /health   {"ok": true, "ready": true|false} — ready once the model
                 has loaded (that takes a while after start)
  POST /speak    {"text": "…"} -> the words as a wav, cloned from
                 ~/.local/share/exo-ear/voice/keeper.wav (design.py made
                 it). 503 while still loading; 400 for no text.
                 With "stream": true the sound comes while it is being made,
                 as bare 16-bit samples in chunks, the rate in X-Sample-Rate
  GET  /warm     says a word to nobody if the voice has been idle, so the
                 model is back in memory before the reply needs it

The model loads once, on a thread, so the health door answers at once. One
reply is made at a time. It stops when the ear that started it stops
(its parent process changes), so a reinstall never leaves one running, and
it logs every step to stdout, which lands in the ear's log.

It touches engine.py (the model call), ../sounds.py (the wav), and
voices.json (the default model). The HTTP part takes any `synthesize`
function, so tests/test_ear.py runs it with a fake model.

Prompt that produced this (technical part): the Keeper gets its own voice,
designed from scratch and run locally.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import sounds  # noqa: E402

DEFAULT_PORT = 8766
TEXT_LIMIT = 16 * 1024      # a reply is a few sentences


def log(message: str):
    print(f"voice: {message}", flush=True)


class Speaker:
    """Holds the synthesize function once the model is ready; makes one
    reply at a time. `synthesize(text)` returns (samples, rate).
    `pieces(text)`, where the model can do it, yields samples as they are
    made, at `rate`; without it a streamed reply is one big piece."""

    IDLE_SECONDS = 45.0      # quiet this long and the model may have been swapped out of memory

    def __init__(self, synthesize=None, pieces=None, rate: int = 0):
        self.synthesize = synthesize
        self.pieces = pieces
        self.rate = rate
        self._lock = threading.Lock()
        self._last_spoke = None

    @property
    def ready(self) -> bool:
        return self.synthesize is not None

    def speak(self, text: str) -> bytes:
        with self._lock:
            started = time.monotonic()
            samples, rate = self.synthesize(text)
            taken = time.monotonic() - started
        log(f"spoke {len(text.split())} words: {len(samples) / rate:.1f}s of sound, made in {taken:.1f}s")
        return sounds.wav_bytes(samples, rate)

    def stream(self, text: str):
        """Yield (rate, 16-bit sound) pieces of `text` as they are made. If
        whoever asked stops listening, the making stops too."""
        with self._lock:
            started = time.monotonic()
            made, first = 0.0, None
            if self.pieces is None:
                parts, rate = self.synthesize(text)
                parts = [parts]
            else:
                parts, rate = self.pieces(text), self.rate
            for samples in parts:
                made += len(samples) / rate
                first = first or time.monotonic() - started
                yield rate, sounds.pcm16(samples)
            self._last_spoke = time.monotonic()
        log(f"spoke {len(text.split())} words: {made:.1f}s of sound, first of it after {first or 0:.1f}s, "
            f"all in {time.monotonic() - started:.1f}s")

    def warm(self):
        """Run the model once for nobody, if it has been idle. On a Mac short
        of memory an idle model is moved out to disk, and the first reply
        afterwards would pay for bringing it back."""
        if self.pieces is None or (self._last_spoke and time.monotonic() - self._last_spoke < self.IDLE_SECONDS):
            return
        for _ in self.stream("Hello there."):
            pass


def make_server(speaker: Speaker, port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    """The HTTP server for `speaker`, bound to 127.0.0.1 (port 0 = any free one)."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):
            pass

        def _send(self, status: int, body: bytes, content_type: str = "application/json"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _local(self) -> bool:
            # Only this Mac's own programs: a web page pointed at 127.0.0.1
            # by a hostile domain carries that domain as its Host.
            return (self.headers.get("Host") or "").split(":")[0] in ("127.0.0.1", "localhost")

        def do_GET(self):
            if not self._local():
                return self._send(403, b'{"error": "forbidden"}')
            if self.path == "/health":
                return self._send(200, json.dumps({"ok": True, "ready": speaker.ready}).encode())
            if self.path == "/warm":
                if speaker.ready:
                    threading.Thread(target=speaker.warm, daemon=True).start()
                return self._send(200, b'{"ok": true}')
            self._send(404, b'{"error": "not found"}')

        def do_POST(self):
            if not self._local():
                return self._send(403, b'{"error": "forbidden"}')
            if self.path != "/speak":
                return self._send(404, b'{"error": "not found"}')
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length <= 0 or length > TEXT_LIMIT:
                self.close_connection = True
                return self._send(400, b'{"error": "bad body"}')
            try:
                asked = json.loads(self.rfile.read(length).decode("utf-8"))
                text, streamed = str(asked.get("text") or "").strip(), bool(asked.get("stream"))
            except (ValueError, AttributeError, UnicodeDecodeError):
                text, streamed = "", False
            if not text:
                return self._send(400, b'{"error": "text required"}')
            if not speaker.ready:
                return self._send(503, b'{"error": "still loading the voice"}')
            if streamed:
                return self._stream(text)
            try:
                body = speaker.speak(text)
            except Exception as exc:        # a failed reply must not stop the server
                log(f"could not speak that ({exc!r})")
                return self._send(500, json.dumps({"error": str(exc)[:200]}).encode())
            self._send(200, body, "audio/wav")

        def _stream(self, text: str):
            # Send each piece the moment it exists, as an HTTP "chunk" (its
            # length, then it). The headers wait for the first piece, so a
            # model that fails at once is still an honest 500. One that fails
            # later drops the line without the closing chunk, which the ear
            # sees as cut short.
            begun = False
            pieces = speaker.stream(text)
            try:
                for rate, sound in pieces:
                    if not begun:
                        begun = True
                        self.send_response(200)
                        self.send_header("Content-Type", "audio/L16")
                        self.send_header("X-Sample-Rate", str(rate))
                        self.send_header("Transfer-Encoding", "chunked")
                        self.end_headers()
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(sound), sound))
                    self.wfile.flush()
                if not begun:
                    return self._send(500, b'{"error": "the model made no sound"}')
                self.wfile.write(b"0\r\n\r\n")
            except Exception as exc:
                log(f"could not finish speaking that ({exc!r})")
                self.close_connection = True
                if not begun:
                    self._send(500, json.dumps({"error": str(exc)[:200]}).encode())
            finally:
                pieces.close()       # lets the next reply in, however this one ended

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def leave_with_parent(parent: int):
    """Stop when the ear that started us stops: its process number is no
    longer our parent's (a gone parent hands us to launchd)."""
    while True:
        time.sleep(1.0)
        if os.getppid() != parent:
            log("the ear that started the voice has stopped; so does the voice")
            os._exit(0)


def main(argv=None):
    keeper_defaults = json.loads((HERE / "voices.json").read_text())["keeper"]
    parser = argparse.ArgumentParser(description="Serve the Keeper's voice on this Mac only.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--model", default=keeper_defaults["clone_model"])
    parser.add_argument("--home", default=os.environ.get("EXO_EAR_HOME") or "~/.local/share/exo-ear")
    args = parser.parse_args(argv)
    log(f"starting (python {sys.version.split()[0]}, {sys.executable})")
    folder = pathlib.Path(args.home).expanduser() / "voice"
    clip, about = folder / "keeper.wav", folder / "keeper.json"
    if not clip.exists() or not about.exists():
        log(f"no designed voice at {clip}; run voice/design.py first. stopping.")
        return 1
    reference_text = json.loads(about.read_text())["sample"]

    speaker = Speaker()
    server = make_server(speaker, args.port)
    threading.Thread(target=leave_with_parent, args=(os.getppid(),), daemon=True).start()

    def load():
        # The model loads off the server thread, so /health answers "not
        # ready" meanwhile and the ear falls back to the Mac voice until then.
        try:
            import engine
            model = engine.load(args.model)
            speaker.rate = int(model.sample_rate)
            speaker.pieces = lambda text: engine.clone_pieces(model, text, str(clip), reference_text)
            speaker.warm()       # the first run is several seconds slower; nobody should wait for it
            speaker.synthesize = lambda text: engine.clone(model, text, str(clip), reference_text)
            log(f"ready on 127.0.0.1:{args.port}, cloning from {clip}")
        except Exception as exc:
            log(f"could not load the voice model ({exc!r}); the ear will use the Mac voice")
    threading.Thread(target=load, daemon=True).start()
    log(f"listening on 127.0.0.1:{args.port} (loading the model)")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())

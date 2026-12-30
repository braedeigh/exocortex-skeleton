#!/usr/bin/env python3
"""The designed voices (the Keeper's, and House's), as a small server on
this Mac: send it words, get back a wav of them in that voice.

ear.py starts this beside itself (with the voice venv's python, only when
that venv and keeper.wav or house.wav exist) and asks it for every Keeper
or House reply. It runs
on 127.0.0.1 only, so nothing leaves the machine, and it is a separate
process because the voice library needs Python 3.11+ and the ear's venv is
3.9. Three doors:

  GET  /health   {"ok": true, "ready": true|false} — ready once the model
                 has loaded (that takes a while after start)
  POST /speak    {"text": "…", "voice": "keeper"|"house"} -> the words as
                 a wav, cloned from ~/.local/share/exo-ear/voice/<voice>.wav
                 (design.py made it; "keeper" when no voice is named). 503
                 while still loading; 400 for no text; 404 for a voice that
                 hasn't been designed.
                 With "stream": true the sound comes while it is being made,
                 as bare 16-bit samples in chunks, the rate in X-Sample-Rate
  GET  /warm     says a word to nobody if the voice has been idle, so the
                 model is back in memory before the reply needs it

The model loads once, on a thread, so the health door answers at once. Every
voice is the same small clone model with a different sample clip, so a
second voice costs no more memory. One reply is made at a time. It stops when the ear that started it stops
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
    """Holds each voice's functions once the model is ready; makes one reply
    at a time. A voice is `synthesize(text)`, returning (samples, rate), and
    `pieces(text)`, where the model can do it, yielding samples as they are
    made, at `rate`; without it a streamed reply is one big piece. The
    functions given here are the "keeper" voice; add() puts in another."""

    IDLE_SECONDS = 45.0      # quiet this long and the model may have been swapped out of memory

    def __init__(self, synthesize=None, pieces=None, rate: int = 0):
        self.rate = rate
        self.voices = {}         # name -> (synthesize, pieces)
        if synthesize is not None:
            self.add("keeper", synthesize, pieces)
        self._lock = threading.Lock()
        self._last_spoke = None

    def add(self, name: str, synthesize, pieces=None):
        self.voices[name] = (synthesize, pieces)

    @property
    def ready(self) -> bool:
        return bool(self.voices)

    def _voice(self, name):
        """The (synthesize, pieces) of a voice: the one named, else the
        Keeper's, else whichever there is."""
        if name:
            return self.voices[name]
        return self.voices.get("keeper") or next(iter(self.voices.values()))

    def speak(self, text: str, voice: str | None = None) -> bytes:
        synthesize, _pieces = self._voice(voice)
        with self._lock:
            started = time.monotonic()
            samples, rate = synthesize(text)
            taken = time.monotonic() - started
        log(f"spoke {len(text.split())} words: {len(samples) / rate:.1f}s of sound, made in {taken:.1f}s")
        return sounds.wav_bytes(samples, rate)

    def stream(self, text: str, voice: str | None = None):
        """Yield (rate, 16-bit sound) pieces of `text` as they are made, in
        the voice named. If whoever asked stops listening, the making stops
        too."""
        synthesize, pieces = self._voice(voice)
        with self._lock:
            started = time.monotonic()
            made, first = 0.0, None
            if pieces is None:
                parts, rate = synthesize(text)
                parts = [parts]
            else:
                parts, rate = pieces(text), self.rate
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
        if not self.voices or self._voice(None)[1] is None or (
                self._last_spoke and time.monotonic() - self._last_spoke < self.IDLE_SECONDS):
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
                voice = str(asked.get("voice") or "") or None
            except (ValueError, AttributeError, UnicodeDecodeError):
                text, streamed, voice = "", False, None
            if not text:
                return self._send(400, b'{"error": "text required"}')
            if not speaker.ready:
                return self._send(503, b'{"error": "still loading the voice"}')
            if voice and voice not in speaker.voices:
                return self._send(404, json.dumps({"error": f"no {voice} voice designed yet"}).encode())
            if streamed:
                return self._stream(text, voice)
            try:
                body = speaker.speak(text, voice)
            except Exception as exc:        # a failed reply must not stop the server
                log(f"could not speak that ({exc!r})")
                return self._send(500, json.dumps({"error": str(exc)[:200]}).encode())
            self._send(200, body, "audio/wav")

        def _stream(self, text: str, voice: str | None = None):
            # Send each piece the moment it exists, as an HTTP "chunk" (its
            # length, then it). The headers wait for the first piece, so a
            # model that fails at once is still an honest 500. One that fails
            # later drops the line without the closing chunk, which the ear
            # sees as cut short.
            begun = False
            pieces = speaker.stream(text, voice)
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
    # Every voice designed so far: its clip and the words it says (the
    # clone needs both), read once here.
    designed = {}
    for name in json.loads((HERE / "voices.json").read_text()):
        clip, about = folder / f"{name}.wav", folder / f"{name}.json"
        if clip.exists() and about.exists():
            designed[name] = (str(clip), json.loads(about.read_text())["sample"])
        else:
            log(f"no {name} voice designed yet ({clip}); asking for it will be refused")
    if not designed:
        log("no designed voice at all; run voice/design.py first. stopping.")
        return 1

    speaker = Speaker()
    server = make_server(speaker, args.port)
    threading.Thread(target=leave_with_parent, args=(os.getppid(),), daemon=True).start()

    def load():
        # The model loads off the server thread, so /health answers "not
        # ready" meanwhile and the ear falls back to the Mac voice until then.
        try:
            import engine
            model = engine.load(args.model)
            # Warm the model up on a speaker of its own first (the first run
            # is several seconds slower; nobody should wait for it), and only
            # then hand the voices over, which is what makes /health ready.
            loaded = Speaker(rate=int(model.sample_rate))
            for name, (clip, words) in designed.items():
                # Default arguments pin this voice's clip to its own functions.
                loaded.add(name, lambda text, clip=clip, words=words: engine.clone(model, text, clip, words),
                           lambda text, clip=clip, words=words: engine.clone_pieces(model, text, clip, words))
            loaded.warm()
            speaker.rate = loaded.rate
            speaker.voices = loaded.voices
            log(f"ready on 127.0.0.1:{args.port}, voices: " + ", ".join(designed))
        except Exception as exc:
            log(f"could not load the voice model ({exc!r}); the ear will use the Mac voice")
    threading.Thread(target=load, daemon=True).start()
    log(f"listening on 127.0.0.1:{args.port} (loading the model)")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())

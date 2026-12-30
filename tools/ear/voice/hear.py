#!/usr/bin/env python3
"""The ear's hearing, as a small server on this Mac: send it sound, get back
the words.

ear.py starts this beside itself and asks it for every stretch of talk, and
several times a second while she is still talking. The model is Parakeet, which
runs on the Mac's graphics chip and hears four seconds of talk in about a tenth
of a second on an M1, so one model does both jobs: the words as they come and
the final ones. Nothing leaves the machine. It is a process of its own because
the model library needs Python 3.11+ and the ear's venv is 3.9; it shares the
voice's venv, which already has that library. Two doors, on 127.0.0.1 only:

  GET  /health   {"ok": true, "ready": true|false}
  POST /hear     bare 16-bit samples, 16,000 a second -> {"text": "…"}.
                 503 while the model is still loading

It stops when the ear that started it stops. If it can't run, ear.py uses
Whisper instead (FastTranscriber there). The server takes any `transcribe`
function, so tests/test_ear.py runs it with a fake model.

Prompt that produced this: "what would it take to make the voice transcription
faster and more accurate"; "ideally it would transcribe words as they come out
or near that fast".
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

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from serve import leave_with_parent  # noqa: E402

DEFAULT_PORT = 8767
MODEL = "mlx-community/parakeet-tdt-0.6b-v2"
SOUND_LIMIT = 16000 * 2 * 120        # two minutes; the ear cuts a stretch at 30 seconds


def log(message: str):
    print(f"hearing: {message}", flush=True)


class Listener:
    """Holds the transcribe function once the model is ready; one stretch of
    sound at a time. `transcribe(sound)` takes 16-bit samples as bytes."""

    def __init__(self, transcribe=None):
        self.transcribe = transcribe
        self._lock = threading.Lock()

    def hear(self, sound: bytes) -> str:
        with self._lock:
            return self.transcribe(sound)


def make_server(listener: Listener, port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    """The HTTP server for `listener`, bound to 127.0.0.1 (port 0 = any free one)."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):
            pass

        def _send(self, status: int, answer: dict):
            body = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _local(self) -> bool:
            # Only this Mac's own programs: a web page pointed at 127.0.0.1
            # by a hostile domain carries that domain as its Host.
            return (self.headers.get("Host") or "").split(":")[0] in ("127.0.0.1", "localhost")

        def do_GET(self):
            if not self._local():
                return self._send(403, {"error": "forbidden"})
            if self.path == "/health":
                return self._send(200, {"ok": True, "ready": listener.transcribe is not None})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            self.close_connection = True
            if not self._local():
                return self._send(403, {"error": "forbidden"})
            if self.path != "/hear":
                return self._send(404, {"error": "not found"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length <= 0 or length > SOUND_LIMIT or length % 2:
                return self._send(400, {"error": "bad sound"})
            sound = self.rfile.read(length)
            if listener.transcribe is None:
                return self._send(503, {"error": "still loading"})
            try:
                text = listener.hear(sound)
            except Exception as exc:        # one bad stretch must not stop the hearing
                log(f"could not make that out ({exc!r})")
                return self._send(500, {"error": str(exc)[:200]})
            self._send(200, {"text": text})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def load(model_name: str):
    """Load the model and return its transcribe function, already warmed up.

    Its numbers are kept at half size (bfloat16): half the memory, which is
    what decides the speed on an 8 GB Mac, and the same words on every
    recording it was compared on."""
    import mlx.core as mx
    import numpy as np
    from mlx.utils import tree_map
    from mlx_audio.stt.utils import load_model
    model = load_model(model_name)
    model.update(tree_map(lambda numbers: numbers.astype(mx.bfloat16)
                          if mx.issubdtype(numbers.dtype, mx.floating) else numbers, model.parameters()))
    mx.eval(model.parameters())
    mx.clear_cache()
    mx.set_cache_limit(256 * 2**20)        # don't sit on memory between stretches

    def transcribe(sound: bytes) -> str:
        samples = np.frombuffer(sound, "<i2").astype(np.float32) / 32768.0
        return model.generate(mx.array(samples)).text.strip()
    transcribe(bytes(2 * 16000 * 2))
    return transcribe


def main(argv=None):
    parser = argparse.ArgumentParser(description="Turn speech into words, on this Mac only.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--model", default=MODEL)
    args = parser.parse_args(argv)
    listener = Listener()
    server = make_server(listener, args.port)
    threading.Thread(target=leave_with_parent, args=(os.getppid(),), daemon=True).start()
    log(f"listening on 127.0.0.1:{args.port} (loading {args.model}; the first time downloads it)")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    # The model is loaded here on the main thread but used on the server's:
    # one at a time (Listener's lock), which is all it needs.
    started = time.monotonic()
    try:
        listener.transcribe = load(args.model)
    except Exception as exc:
        log(f"could not load the model ({exc!r}); the ear will use Whisper")
        return 1
    log(f"ready after {time.monotonic() - started:.1f}s")
    threading.Event().wait()


if __name__ == "__main__":
    sys.exit(main())

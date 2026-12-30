#!/usr/bin/env python3
"""The hearing for the phone's ear: a small server on this machine that turns
sound into words, so what the phone hears goes to this machine and to no
outside service.

ear_hearing.py starts this the first time the phone's ear needs it and asks
it for every stretch of talk. It is the room listener's own server
(tools/ear/voice/hear.py: the same two doors on 127.0.0.1, the same lock,
the same limits) with a different engine underneath: Parakeet through onnx,
which runs on an ordinary processor (the Mac's runs on Apple's graphics
chip). On this machine it hears eleven seconds of talk in about two.

  GET  /health   {"ok": true, "ready": true|false}
  POST /hear     bare 16-bit samples, 16,000 a second -> {"text": "…"}

It stops by itself after config.EAR_HEARING_IDLE_HOURS with nothing heard,
so the model's memory (about a gigabyte) is only held while she uses it.

Prompt that produced this (technical part): "talk into the ear just from a
button on my phone … the same as the ear is being wired up".
"""
from __future__ import annotations

import argparse
import pathlib
import sys
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "ear" / "voice"))
import config      # noqa: E402
import hear        # noqa: E402   the room listener's server, reused


def load(model_name: str):
    """Load Parakeet through onnx and return its transcribe function, warmed
    up on two seconds of silence so the first real stretch isn't slow."""
    import numpy as np
    import onnx_asr
    model = onnx_asr.load_model(model_name, quantization="int8")

    def transcribe(sound: bytes) -> str:
        samples = np.frombuffer(sound, "<i2").astype(np.float32) / 32768.0
        return str(model.recognize(samples, sample_rate=16000) or "").strip()
    transcribe(bytes(2 * 16000 * 2))
    return transcribe


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Turn speech into words, on this machine only.")
    parser.add_argument("--port", type=int, default=config.EAR_HEARING_PORT)
    parser.add_argument("--model", default=config.EAR_HEARING_MODEL)
    parser.add_argument("--idle-hours", type=float, default=config.EAR_HEARING_IDLE_HOURS)
    args = parser.parse_args(argv)

    listener = hear.Listener()
    server = hear.make_server(listener, args.port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"hearing: listening on 127.0.0.1:{args.port} (loading {args.model})", flush=True)
    started = time.monotonic()
    try:
        transcribe = load(args.model)
    except Exception as exc:
        print(f"hearing: could not load the model ({exc!r})", flush=True)
        return 1

    # Note the time of every stretch heard, for the idle stop below.
    last_heard = [time.monotonic()]

    def noted(sound: bytes) -> str:
        last_heard[0] = time.monotonic()
        return transcribe(sound)
    listener.transcribe = noted
    print(f"hearing: ready after {time.monotonic() - started:.1f}s", flush=True)

    # Stop when nothing has been heard for the idle time; ear_hearing.py
    # starts it again on the next stretch.
    idle_seconds = args.idle_hours * 3600
    while time.monotonic() - last_heard[0] < idle_seconds:
        time.sleep(30)
    print("hearing: nothing to hear for a while; stopping", flush=True)
    server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())

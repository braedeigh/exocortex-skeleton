#!/usr/bin/env python3
"""Measure whether the Keeper's voice can run well on this Mac, before
anything is designed or installed.

Run it from tools/ear with the voice's own python:

    voice/venv/bin/python3 voice/check.py

It prints the chip, the memory and the Python version, then makes one
sentence in a designed voice (the VoiceDesign model, what design.py uses)
and says the same sentence again cloned from that clip (the Base model,
what serve.py uses for every reply). For each it prints how long the sound
is, how long it took, and the most memory used. A reply is two or three
sentences: if one sentence takes more than a few seconds to clone, the
Keeper's voice will lag behind its words, and a smaller or quantized model
(--clone-model) is worth trying. Nothing is kept except the two clips,
written to ~/.local/share/exo-ear/voice/check-*.wav to listen to.

It touches engine.py (the model calls), voices.json (the description and
model names) and ../sounds.py (writing the wavs).

Prompt that produced this (technical part): no published speed numbers for
this model on an M1/M2 — measure it on the Mac first.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import platform
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import sounds  # noqa: E402

TEST_SENTENCE = "Well now, that sounds like it was a long day. Rest a while, and tell me the part you keep coming back to."


def voice_home() -> pathlib.Path:
    path = pathlib.Path(os.environ.get("EXO_EAR_HOME") or "~/.local/share/exo-ear").expanduser() / "voice"
    path.mkdir(parents=True, exist_ok=True)
    return path


def sysctl(name: str) -> str:
    try:
        return subprocess.run(["sysctl", "-n", name], capture_output=True, text=True).stdout.strip()
    except OSError:
        return ""


def describe_machine() -> list:
    """Lines about this machine: chip, memory, Python."""
    memory = sysctl("hw.memsize")
    gigabytes = f"{int(memory) / 2**30:.0f} GB" if memory.isdigit() else "unknown"
    return [f"chip:    {sysctl('machdep.cpu.brand_string') or platform.machine()}",
            f"memory:  {gigabytes}",
            f"python:  {platform.python_version()} ({sys.executable})"]


def timing_line(label: str, seconds_of_sound: float, seconds_taken: float, memory_gb) -> str:
    """One measured result in words. Faster than real time means a reply
    could, in principle, be spoken as fast as it is made."""
    speed = seconds_of_sound / seconds_taken if seconds_taken else 0.0
    memory = f", peak memory {memory_gb:.1f} GB" if memory_gb else ""
    return (f"{label}: {seconds_of_sound:.1f}s of sound in {seconds_taken:.1f}s "
            f"({speed:.2f}x real time){memory}")


def main(argv=None):
    keeper = json.loads((HERE / "voices.json").read_text())["keeper"]
    parser = argparse.ArgumentParser(description="Time the Keeper's voice on this Mac.")
    parser.add_argument("--design-model", default=keeper["design_model"])
    parser.add_argument("--clone-model", default=keeper["clone_model"])
    args = parser.parse_args(argv)
    for line in describe_machine():
        print(line, flush=True)
    if platform.machine() != "arm64":
        print("this isn't an Apple-silicon Mac: the voice model (mlx) can't run here.", file=sys.stderr)
        return 1
    import engine
    home = voice_home()

    # The design model makes a clip; then it is let go, the way design.py
    # and serve.py never hold both at once.
    model = engine.load(args.design_model)
    started = time.monotonic()
    samples, rate = engine.design(model, TEST_SENTENCE, keeper["description"], keeper.get("language", "English"))
    taken = time.monotonic() - started
    designed = sounds.write_wav(home / "check-designed.wav", samples, rate)
    print(timing_line("design", len(samples) / rate, taken, engine.peak_memory_gb()), flush=True)
    del model

    model = engine.load(args.clone_model)
    started = time.monotonic()
    samples, rate = engine.clone(model, TEST_SENTENCE, str(designed), TEST_SENTENCE)
    taken = time.monotonic() - started
    sounds.write_wav(home / "check-cloned.wav", samples, rate)
    print(timing_line("clone ", len(samples) / rate, taken, engine.peak_memory_gb()), flush=True)
    print(f"the two clips: {home}/check-designed.wav and check-cloned.wav (afplay plays them)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Design a voice, once — the Keeper's, or House's: make a few voices from
its description, listen, and keep the one that sounds right.

Run it from tools/ear with the voice's own python:

    voice/venv/bin/python3 voice/design.py                 the Keeper's
    voice/venv/bin/python3 voice/design.py --voice house   House's

The description and the sample sentence are in voices.json (under the
voice's name);
`--description "…"` tries different words without editing the file. Each
round makes four candidates of the sample sentence with the VoiceDesign
model and plays each one with macOS `afplay`. Then it asks: a number keeps
that one, p plays them again, r makes four more, q stops without keeping
anything.

The one kept is written to ~/.local/share/exo-ear/voice/ under the voice's
name (keeper, house or spark):

  <name>.wav    the clip; every reply is cloned from it (serve.py), which is
                what keeps the voice the same from one day to the next
  <name>.json   what it says (the clone needs the exact words), the
                description, the model, and when it was made

`--auto` makes the candidates without playing them or asking, and keeps one
by its median pitch (pitch_of), as the voice's `auto_pick` in voices.json
says: "lowest" (the default, for a voice described as low, like House's) or
"middle" (the one nearest the others' median, the least extreme, for Spark's).
A fair guess when nobody is there to listen. It prints each one's pitch.

Doing this again replaces both. The design model is big (1.7B): on a Mac
with 8 GB of memory, next to the ear's Whisper, it may not fit, so it says
so first and suggests pausing the ear (`ear.py --uninstall`, then
`ear.py --install` after). It touches engine.py, voices.json, ../sounds.py.

Prompt that produced this (technical part): "How do I design one for you?";
"Design from scratch as your voice" — designed from a description, not
cloned from a person.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
from datetime import datetime

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import sounds  # noqa: E402

CANDIDATES = 4


def voice_home() -> pathlib.Path:
    path = pathlib.Path(os.environ.get("EXO_EAR_HOME") or "~/.local/share/exo-ear").expanduser() / "voice"
    path.mkdir(parents=True, exist_ok=True)
    return path


def parse_choice(answer: str, count: int = CANDIDATES):
    """What she typed at the prompt: a candidate's number (1-based, as an
    int), "again" (r), "replay" (p), "quit" (q), or None for anything else."""
    answer = (answer or "").strip().lower()
    if answer.isdigit() and 1 <= int(answer) <= count:
        return int(answer)
    return {"r": "again", "p": "replay", "q": "quit"}.get(answer[:1] if answer else "")


def pitch_of(samples, rate: int) -> float:
    """The voice's median pitch in Hz: each 40 ms of sound loud enough to be
    speech is autocorrelated (compared with itself shifted), and the shift
    that matches best between 70 and 400 Hz is that moment's pitch. A rough
    measure, good enough to tell a low voice from a higher one."""
    import numpy as np
    sound = np.asarray(samples, dtype=float)
    size = int(rate * 0.04)
    loud = 0.3 * np.sqrt(np.mean(sound ** 2)) if len(sound) else 0
    shortest, longest = int(rate / 400), int(rate / 70)
    pitches = []
    for start in range(0, len(sound) - size, size):
        frame = sound[start:start + size] - sound[start:start + size].mean()
        if np.sqrt(np.mean(frame ** 2)) < loud:
            continue
        match = np.correlate(frame, frame, mode="full")[size - 1:]
        if match[0] <= 0:
            continue
        shift = shortest + int(np.argmax(match[shortest:longest]))
        if match[shift] / match[0] > 0.3:
            pitches.append(rate / shift)
    return float(np.median(pitches)) if pitches else 0.0


def memory_advice(memory_bytes, ear_running: bool):
    """A warning to show before loading the design model, or None. The 1.7B
    design model wants several GB; with 8 GB or less and the ear (Whisper)
    running beside it, the Mac may grind or the model fail to load."""
    if not memory_bytes or memory_bytes > 8 * 2**30 or not ear_running:
        return None
    return ("This Mac has 8 GB of memory or less and the ear is running. The design model may not "
            "fit beside it. To stop the ear for now: ./venv/bin/python3 ear.py --uninstall "
            "(and ./venv/bin/python3 ear.py --install afterwards).")


def keeper_record(sample: str, description: str, model: str, language: str, when: datetime) -> dict:
    """<voice>.json: everything needed to clone from <voice>.wav later."""
    return {"sample": sample, "description": description, "model": model,
            "language": language, "made_at": when.isoformat(timespec="seconds")}


def ear_is_running(home: pathlib.Path) -> bool:
    try:
        pid = int((home.parent / "ear.pid").read_text().strip())
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def memory_bytes():
    try:
        out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout.strip()
        return int(out)
    except (OSError, ValueError):
        return None


def play(path: pathlib.Path):
    if shutil.which("afplay"):
        subprocess.run(["afplay", str(path)])
    else:
        print(f"  (no afplay here; the clip is at {path})")


def auto_choice(pitches, pick: str = "lowest"):
    """Which candidate --auto keeps (numbered from 1), and how it was chosen.
    A candidate with no pitch (silence, noise) is never kept unless all are.
    "lowest" keeps the lowest; "middle" the one nearest the median of them."""
    heard = [(pitch, number) for number, pitch in enumerate(pitches, 1) if pitch > 0]
    if not heard:
        return 1, "the first (none had a pitch)"
    if pick == "middle":
        ordered = sorted(pitch for pitch, _ in heard)
        median = ordered[len(ordered) // 2]
        return min(heard, key=lambda item: (abs(item[0] - median), item[1]))[1], "the middle one"
    return min(heard)[1], "the lowest"


def main(argv=None):
    voices = json.loads((HERE / "voices.json").read_text())
    parser = argparse.ArgumentParser(description="Design a voice (the Keeper's, or House's) and keep the one you like.")
    parser.add_argument("--voice", default="keeper", choices=sorted(voices), help="whose voice (default keeper)")
    parser.add_argument("--description", help="the voice, in words (default: from voices.json)")
    parser.add_argument("--sample", help="the sentence each candidate says (default: from voices.json)")
    parser.add_argument("--model", help="the design model (default: from voices.json)")
    parser.add_argument("--auto", action="store_true",
                        help="don't play or ask: keep one by pitch (voices.json auto_pick)")
    args = parser.parse_args(argv)
    chosen = voices[args.voice]
    args.description = args.description or chosen["description"]
    args.sample = args.sample or chosen["sample"]
    args.model = args.model or chosen["design_model"]
    language = chosen.get("language", "English")
    home = voice_home()

    warning = memory_advice(memory_bytes(), ear_is_running(home))
    if warning:
        print(warning)
        if args.auto:
            print("(--auto: going on anyway)", flush=True)
        elif input("Go on anyway? (y/n) ").strip().lower()[:1] != "y":
            return 1
    import engine
    model = engine.load(args.model)
    print(f"designing the {args.voice} voice\nthe voice: {args.description}\nthe sentence: {args.sample}\n", flush=True)
    folder = home / "candidates"
    folder.mkdir(exist_ok=True)
    while True:
        made, pitches = [], []
        for number in range(1, CANDIDATES + 1):
            print(f"making {number} of {CANDIDATES}…", flush=True)
            samples, rate = engine.design(model, args.sample, args.description, language)
            made.append(sounds.write_wav(folder / f"candidate-{number}.wav", samples, rate))
            pitches.append(pitch_of(samples, rate))
            print(f"  number {number}: median pitch {pitches[-1]:.0f} Hz", flush=True)
        # Nobody listening: keep one by pitch, among those that have one.
        choice = "replay"
        if args.auto:
            choice, how = auto_choice(pitches, chosen.get("auto_pick", "lowest"))
            print(f"--auto: keeping number {choice}, {how}", flush=True)
        while choice == "replay" and not args.auto:
            for number, path in enumerate(made, 1):
                print(f"  {number}", flush=True)
                play(path)
            choice = None
            while choice is None:
                choice = parse_choice(input(f"1-{CANDIDATES} keeps that one, p plays them again, "
                                            "r makes four more, q stops: "))
        if choice == "quit":
            print("nothing kept.")
            return 0
        if choice == "again":
            continue
        shutil.copyfile(made[choice - 1], home / f"{args.voice}.wav")
        record = keeper_record(args.sample, args.description, args.model, language, datetime.now())
        (home / f"{args.voice}.json").write_text(json.dumps(record, indent=2) + "\n")
        print(f"kept number {choice}: {home / (args.voice + '.wav')}\n"
              f"the ear uses it after a reinstall: ./venv/bin/python3 ear.py --install")
        return 0


if __name__ == "__main__":
    sys.exit(main())

"""Sound files for the ear, made and read with nothing but the standard library.

Two jobs:

  the ear's cues    the little sounds the ear makes instead of talking: a
                    listening chime, a blip when it starts hearing you, a
                    thinking chime, a done sound for sent and for saved, and
                    a notice tap, a waiting chime (a session wants her), and an error sound. They are built here from plain sine tones
                    with a soft start and a slow fade (CUES, make_cue), and
                    written once to ~/.local/share/exo-ear/sounds/. No sound
                    files are downloaded or kept in the repo.
  reading a sound   how long a wav lasts (duration) and its loudness shape,
                    about twenty values a second (envelope), which the page
                    draws behind the cards while the Keeper speaks.

It also writes wavs from samples (write_wav, wav_bytes), which the Keeper's
voice scripts in voice/ use for what the model makes.

Pure Python and safe on Python 3.9 (the ear's own venv on the Mac); the
voice scripts run it on 3.11+. Nothing here plays a sound: ear.py does
that with macOS `afplay`. It touches

  ear.py           Cues plays these on the ear's state changes; the Keeper's
                   reply is measured with duration() and envelope()
  voice/*.py       write what the voice model makes with write_wav / wav_bytes
  tests/test_ear.py  checks the cues are valid, short and quiet, and that
                   the envelope has the right length

Prompt that produced this (technical part): "a chime or some other noise
indicating listening or whatnot ... a chime or noise for loading or talking.
Listening could just be a short blip"; "a little listening chime or something
so I know it's working".
"""
from __future__ import annotations

import io
import math
import pathlib
import struct
import wave

CUE_RATE = 22050          # samples a second for the cues; plenty for soft tones

# The cues, each a list of notes: (frequency in Hz, start in seconds, length
# in seconds, loudness 0..1). Loudness stays well under full scale (about a
# quarter at most): these are meant to be heard across a quiet room, not to
# startle. Change a note here and bump CUE_VERSION so the files are remade.
CUE_VERSION = 1
CUES = {
    # listening: a soft, clear rising pair — "I'm here and ready".
    "listening": [(659.3, 0.00, 0.30, 0.20), (880.0, 0.12, 0.34, 0.20)],
    # blip: one short high tick when it starts hearing you.
    "blip":      [(1046.5, 0.00, 0.08, 0.11)],
    # thinking: two low soft notes, once — "it's gone to the Keeper".
    "thinking":  [(392.0, 0.00, 0.45, 0.15), (587.3, 0.18, 0.50, 0.13)],
    # sent: a warm falling pair — "done, and answered".
    "sent":      [(880.0, 0.00, 0.26, 0.17), (659.3, 0.14, 0.36, 0.17)],
    # saved: a single soft low note — "kept, quietly".
    "saved":     [(293.7, 0.00, 0.50, 0.18)],
    # notice: a neutral double tap — "read the screen".
    "notice":    [(523.3, 0.00, 0.07, 0.15), (523.3, 0.16, 0.07, 0.15)],
    # house: a low, warm rising three — "you're talking to the house now".
    "house":     [(261.6, 0.00, 0.34, 0.16), (329.6, 0.12, 0.34, 0.15), (392.0, 0.24, 0.45, 0.14)],
    # spark: a bright quick rising three, higher than the house's — "you're
    # talking to Spark now".
    "spark":     [(523.3, 0.00, 0.20, 0.14), (659.3, 0.09, 0.20, 0.13), (987.8, 0.18, 0.34, 0.12)],
    # waiting: a soft low-high pair, quieter than the listening chime —
    # "a session is waiting on you". Plays at most every five minutes while
    # something is unheard (ear_notices.Bell).
    "waiting":   [(440.0, 0.00, 0.30, 0.13), (554.4, 0.16, 0.40, 0.12)],
    # error: three low falling notes — "something is wrong, look at the
    # screen". The one cue meant to be unmistakable, still never loud.
    "error":     [(392.0, 0.00, 0.20, 0.22), (329.6, 0.20, 0.20, 0.22), (261.6, 0.40, 0.32, 0.22)],
}


# ---------------------------------------------------------------------------
# Making the cues.
# ---------------------------------------------------------------------------

def tone_samples(notes, rate: int = CUE_RATE) -> list:
    """Mix notes into one list of samples, -1..1. Each note rises over 8 ms
    (so it doesn't click) and then fades away exponentially, which is what
    makes a sine sound like a soft bell rather than a beep. A quiet second
    harmonic adds a little warmth."""
    end = max(start + length for _freq, start, length, _gain in notes)
    samples = [0.0] * int(math.ceil((end + 0.02) * rate))
    for frequency, start, length, gain in notes:
        first = int(start * rate)
        count = int(length * rate)
        attack = max(1, int(0.008 * rate))
        for i in range(count):
            t = i / rate
            shape = min(1.0, i / attack) * math.exp(-4.5 * i / count)
            wave_value = math.sin(2 * math.pi * frequency * t) + 0.18 * math.sin(4 * math.pi * frequency * t)
            samples[first + i] += gain * shape * wave_value / 1.18
    return [max(-1.0, min(1.0, s)) for s in samples]


# Swells: a sound that breathes in and out rather than being struck, each
# (the notes' frequencies in Hz, length in seconds, loudness at its fullest).
# "breath" is the thinking sound, repeated while a reply is on its way: a
# warm low note and a quiet fifth above it, rising and falling over two
# seconds, far softer than any cue so that she can talk over it.
# [prompt: "some kind of gentle noise that happens when something is
#  thinking. like a gentle in and out of something with a small nice sound"]
SWELLS = {
    "breath": ((293.7, 440.0), 2.2, 0.06),
}


def swell_samples(frequencies, seconds: float, peak: float, rate: int = CUE_RATE) -> list:
    """One slow breath of sound: the notes together under a raised-cosine
    envelope (silent, up to `peak` at the middle, silent again), so it has no
    edge to click or startle. The upper notes sit a little quieter."""
    count = int(seconds * rate)
    weights = [1.0] + [0.45] * (len(frequencies) - 1)
    whole = sum(weights)
    samples = []
    for i in range(count):
        t = i / rate
        shape = 0.5 - 0.5 * math.cos(2 * math.pi * i / count)
        wave_value = sum(w * math.sin(2 * math.pi * f * t) for f, w in zip(frequencies, weights)) / whole
        samples.append(peak * shape * wave_value)
    return samples


def make_cue(name: str, folder: pathlib.Path) -> pathlib.Path:
    """The cue's wav file, written into `folder` the first time it is asked
    for. The version is in the name, so a changed cue is a new file."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}-v{CUE_VERSION}.wav"
    if not path.exists():
        samples = swell_samples(*SWELLS[name]) if name in SWELLS else tone_samples(CUES[name])
        write_wav(path, samples, CUE_RATE)
    return path


# ---------------------------------------------------------------------------
# Writing wavs.
# ---------------------------------------------------------------------------

def _pcm16(samples) -> bytes:
    """Samples -1..1 as 16-bit little-endian sound data. A numpy array (what
    the voice model gives) is converted in one step; a plain list one by one."""
    if hasattr(samples, "astype"):
        import numpy as np
        return (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    return b"".join(struct.pack("<h", int(max(-1.0, min(1.0, s)) * 32767)) for s in samples)


def pcm16(samples) -> bytes:
    """Samples -1..1 as bare 16-bit sound, with no wav header around it."""
    return _pcm16(samples)


def wav_bytes(samples, rate: int) -> bytes:
    """A whole mono 16-bit wav file, in memory."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(int(rate))
        out.writeframes(_pcm16(samples))
    return buffer.getvalue()


def write_wav(path, samples, rate: int) -> pathlib.Path:
    path = pathlib.Path(path)
    path.write_bytes(wav_bytes(samples, rate))
    return path


# ---------------------------------------------------------------------------
# Reading a sound: how long, and its loudness shape.
# ---------------------------------------------------------------------------

def duration(path) -> float:
    """Seconds of sound in a wav file."""
    with wave.open(str(path), "rb") as sound:
        return sound.getnframes() / float(sound.getframerate())


def envelope(path, per_second: int = 20) -> list:
    """The sound's loudness, `per_second` values a second, each 0..1 with
    the loudest stretch as 1. Each value is the RMS (average loudness) of
    its slice of the sound. Reads 16-bit wavs, mono or stereo (the first
    channel is used)."""
    with wave.open(str(path), "rb") as sound:
        rate, channels, width = sound.getframerate(), sound.getnchannels(), sound.getsampwidth()
        data = sound.readframes(sound.getnframes())
    if width != 2:
        raise ValueError(f"only 16-bit wavs are read here (this one is {8 * width}-bit)")
    levels = loudness(struct.unpack(f"<{len(data) // 2}h", data)[::channels], rate, per_second)
    return as_shares(levels)


def as_shares(levels: list) -> list:
    """Loudness as a share of the loudest moment, 0..1."""
    loudest = max(levels, default=0.0)
    return [round(level / loudest, 3) if loudest else 0.0 for level in levels]


def loudness(values, rate: int, per_second: int = 20) -> list:
    """The average loudness (RMS) of each slice of 16-bit samples,
    `per_second` slices a second."""
    # Slice at exact boundaries (a slice can be a fraction of a sample
    # long), so a sound of N seconds gives N * per_second values.
    slices = int(math.ceil(len(values) * per_second / float(rate) - 1e-9))
    levels = []
    for index in range(slices):
        piece = values[int(index * rate / per_second):int((index + 1) * rate / per_second)] or (0,)
        levels.append(math.sqrt(sum(v * v for v in piece) / len(piece)) / 32768.0)
    return levels

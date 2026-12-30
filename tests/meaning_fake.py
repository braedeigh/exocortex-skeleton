"""A stand-in for the local meaning model, for tests (semantic._encode).

Each word of a text lands on one of the vector's places, picked by a stable
hash of the word, and the text's vector counts its words. So two texts share
meaning exactly as far as they share words — enough to test what the code
does with similarities, with no model on disk and nothing slow.
"""
import re
import zlib

import numpy

import semantic

_WORD = re.compile(r"[a-z]+")
# Words too common to say anything; leaving them out keeps the fake's
# similarities about the words a test chose.
_SKIP = {"a", "an", "the", "i", "to", "of", "and", "is", "it", "my", "me", "he", "she",
         "his", "her", "in", "on", "at", "for", "with", "again", "about", "this", "that"}


def encode(texts):
    rows = numpy.zeros((len(texts), semantic.DIMENSIONS), numpy.float32)
    for row, text in enumerate(texts):
        for word in _WORD.findall((text or "").lower()):
            if word not in _SKIP:
                rows[row, zlib.crc32(word.encode()) % semantic.DIMENSIONS] += 1
    return rows


def install(monkeypatch):
    """Put the fake in place, and make the model count as present."""
    monkeypatch.setattr(semantic, "_encode", encode)
    monkeypatch.setattr(semantic, "model_ready", lambda name=None: True)

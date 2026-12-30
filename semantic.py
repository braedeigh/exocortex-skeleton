"""Meaning — turning words into vectors with a small model that runs on this machine.

**What this does, in plain English.** Matching her message to a thread by its
words misses a thread she talks about in other words, and fires on an ordinary
word that happens to be an alias. A *vector* is a list of 384 numbers a model
makes from a piece of text, such that texts about the same thing get vectors
pointing the same way. How closely two vectors point the same way (their
*cosine similarity*, from 0 for unrelated to 1 for the same) is how alike in
meaning the two texts are.

This file is the one door to that:

  - `embed(texts)` — the vectors for some texts, one per text, each of length 1.
    The model is all-MiniLM-L6-v2 (picked in a bake-off on her own cards, see
    scripts/meaning_bakeoff.py), run through onnxruntime with its own tokenizer.
    Nothing leaves the machine: no API, no key.
  - `_encode` is the seam the model sits behind. Tests replace it with a fake,
    the way tests replace embeddings._post_json.
  - The two tables (rung 64 in sqlstore.py): `card_vectors`, one row per card
    of hers, and `label_vectors`, one per thread and per person, built from
    their tagged cards by scripts/meaning_index.py each night.
  - `label_vectors(conn, kind)` reads one kind back for the hook, and
    `nearest(vector, table)` ranks them.

The model's files live in config.MEANING_MODEL_DIR (outside the vault).
`fetch_model()` downloads them once, from Hugging Face, by plain HTTPS.

Touches: config.py (which model, where), sqlstore.py (the tables),
scripts/meaning_index.py (fills them), tools/mention_context.py (reads them).
`card_vectors` is kept general so the journal's search box can use it later.

Prompt: "matching by meaning … The model runs locally on this machine. No API,
no key, and her cards never leave the box."
"""
import hashlib
import os
import urllib.request
from pathlib import Path

import numpy

import config

# The models this file knows how to run: where their files come from, and how
# many word pieces of a text they read (the rest is cut off).
MODELS = {
    "all-MiniLM-L6-v2": {
        "url": "https://huggingface.co/Qdrant/all-MiniLM-L6-v2-onnx/resolve/main/",
        "files": ("model.onnx", "tokenizer.json"),
        "max_tokens": 256,
    },
}
# How much of a long text is embedded; a card's start says what it is about.
TEXT_CHARS = 2000
DIMENSIONS = 384

_loaded = {}


def model_name():
    return config.MEANING_MODEL


def model_dir(name=None):
    return Path(config.MEANING_MODEL_DIR) / (name or model_name())


def model_ready(name=None):
    """True when the model's files are on disk."""
    name = name or model_name()
    spec = MODELS.get(name)
    return bool(spec) and all((model_dir(name) / file).is_file() for file in spec["files"])


def fetch_model(name=None):
    """Download the model's files into its folder, once. Each file is written
    beside its final name and renamed into place, so a broken download never
    leaves a half file that looks finished."""
    name = name or model_name()
    spec = MODELS[name]
    folder = model_dir(name)
    folder.mkdir(parents=True, exist_ok=True)
    for file in spec["files"]:
        target = folder / file
        if target.is_file():
            continue
        partial = target.with_name(file + ".part")
        with urllib.request.urlopen(spec["url"] + file, timeout=120) as response, \
                open(partial, "wb") as handle:
            while chunk := response.read(1 << 20):
                handle.write(chunk)
        os.replace(partial, target)
    return folder


def _session(name):
    """The model and tokenizer, loaded once per process."""
    if name not in _loaded:
        import onnxruntime
        from tokenizers import Tokenizer

        folder = model_dir(name)
        tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        tokenizer.enable_truncation(MODELS[name]["max_tokens"])
        tokenizer.enable_padding()
        options = onnxruntime.SessionOptions()
        options.log_severity_level = 3
        session = onnxruntime.InferenceSession(str(folder / "model.onnx"), options,
                                               providers=["CPUExecutionProvider"])
        _loaded[name] = (tokenizer, session, {item.name for item in session.get_inputs()})
    return _loaded[name]


def _encode(texts):
    """The model itself: texts in, one row of DIMENSIONS numbers per text out.

    The model gives a vector for each word piece; the text's vector is their
    average over the real pieces (not the padding). This is "mean pooling",
    the way all-MiniLM-L6-v2 was trained to be read."""
    tokenizer, session, inputs = _session(model_name())
    # Batch texts of like length together: a batch is padded to its longest
    # text, so mixing one long card into short ones makes every row long.
    order = sorted(range(len(texts)), key=lambda index: len(texts[index]))
    ordered = [texts[index] for index in order]
    rows = []
    for start in range(0, len(ordered), 32):
        batch = tokenizer.encode_batch(ordered[start:start + 32])
        ids = numpy.array([item.ids for item in batch], dtype=numpy.int64)
        mask = numpy.array([item.attention_mask for item in batch], dtype=numpy.int64)
        feeds = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in inputs:
            feeds["token_type_ids"] = numpy.zeros_like(ids)
        pieces = session.run(None, feeds)[0]
        weights = mask[:, :, None].astype(numpy.float32)
        rows.append((pieces * weights).sum(axis=1) / numpy.maximum(weights.sum(axis=1), 1))
    if not rows:
        return numpy.zeros((0, DIMENSIONS), numpy.float32)
    out = numpy.empty((len(texts), rows[0].shape[1]), numpy.float32)
    out[order] = numpy.concatenate(rows)
    return out


def unit(rows):
    """Rows scaled to length 1, so a dot product is the cosine similarity. A
    row of zeros stays zeros."""
    rows = numpy.asarray(rows, dtype=numpy.float32)
    norms = numpy.linalg.norm(rows, axis=-1, keepdims=True)
    return rows / numpy.where(norms == 0, 1, norms)


def embed(texts):
    """One length-1 vector per text, as a float32 array (len(texts), DIMENSIONS)."""
    texts = [(text or "")[:TEXT_CHARS] for text in texts]
    if not texts:
        return numpy.zeros((0, DIMENSIONS), numpy.float32)
    return unit(_encode(texts))


def fingerprint(text):
    """A short fingerprint of the exact text embedded, to notice a changed card."""
    return hashlib.sha1((text or "")[:TEXT_CHARS].encode("utf-8")).hexdigest()[:16]


def to_blob(vector):
    return numpy.asarray(vector, dtype=numpy.float32).tobytes()


def from_blob(blob):
    return numpy.frombuffer(blob, dtype=numpy.float32)


def label_vectors(conn, kind, model=None):
    """One kind's vectors for the current model: (slugs, table), the table an
    array with one length-1 row per slug. Empty when there is no index yet."""
    rows = conn.execute("SELECT slug, vector FROM label_vectors WHERE kind = ? AND model = ?"
                        " ORDER BY slug", (kind, model or model_name())).fetchall()
    if not rows:
        return [], numpy.zeros((0, DIMENSIONS), numpy.float32)
    return [row[0] for row in rows], numpy.stack([from_blob(row[1]) for row in rows])


def nearest(vector, slugs, table):
    """Every slug with its similarity to `vector`, nearest first: [(slug, score)]."""
    if not slugs:
        return []
    scores = table @ numpy.asarray(vector, dtype=numpy.float32)
    order = numpy.argsort(-scores, kind="stable")
    return [(slugs[index], float(scores[index])) for index in order]

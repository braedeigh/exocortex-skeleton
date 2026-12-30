#!/usr/bin/env python3
"""The model bake-off for matching by meaning — which small local model to use.

**What this does, in plain English.** The context-on-mention hook can match her
message to a thread by meaning (semantic.py). Which model turns words into
vectors decides how good that matching is and how long each message waits. This
script tries several small models on her own journal and prints, for each:

  - **top 1 / top 3**: hold back a fifth of her thread-tagged cards, build each
    thread's vector from the rest (plus, in a second column, the thread's file),
    and ask, for each held-back card, whether one of its real threads comes out
    nearest, or among the three nearest. The nightly tagger's live tags
    (`card_labels`) are the answer key.
  - **cold run**: the time a fresh Python process takes to load the model and
    turn one message into a vector, which is what the hook pays on every message.

    venv-with-models/bin/python3 scripts/meaning_bakeoff.py
    ... --models model2vec:minishlab/potion-base-8M fastembed:BAAI/bge-small-en-v1.5

It only reads: the cards and labels out of exo.db (read-only), the thread files
out of the vault. Models are fetched into the cache folder the first time.

Prompt: "Model bake-off first. Script it, and report the results … score each
on her own data: for held-out tagged cards, is the right thread among the top 1
and top 3? Also time a cold hook-process run on this machine."
"""
import argparse
import os
import random
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import numpy

DEFAULT_MODELS = (
    "model2vec:minishlab/potion-base-8M",
    "model2vec:minishlab/potion-base-32M",
    "model2vec:minishlab/potion-retrieval-32M",
    "fastembed:sentence-transformers/all-MiniLM-L6-v2",
    "fastembed:BAAI/bge-small-en-v1.5",
)
# How much of a long card is embedded; the start says what it's about.
CARD_CHARS = 2000
HELD_OUT_SHARE = 0.2


def embedder(spec, cache):
    """A function list-of-texts -> unit-length float32 rows, for one model."""
    backend, name = spec.split(":", 1)
    if backend == "model2vec":
        from model2vec import StaticModel
        model = StaticModel.from_pretrained(name)
        encode = lambda texts: numpy.asarray(model.encode(list(texts)), dtype=numpy.float32)
    else:
        from fastembed import TextEmbedding
        model = TextEmbedding(model_name=name, cache_dir=cache)
        encode = lambda texts: numpy.asarray(list(model.embed(list(texts), batch_size=32)),
                                             dtype=numpy.float32)

    def run(texts):
        rows = encode(texts)
        norms = numpy.linalg.norm(rows, axis=1, keepdims=True)
        return rows / numpy.where(norms == 0, 1, norms)
    return run


def her_tagged_cards(database):
    """Her cards with at least one live thread tag: {id: (body, {slugs})}."""
    conn = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    rows = conn.execute(
        "SELECT c.id, c.body, l.slug FROM cards c JOIN card_labels cl ON cl.card_id = c.id"
        " JOIN labels l ON l.id = cl.label_id WHERE c.who = 'B' AND c.deleted_at IS NULL"
        " AND cl.removed_at IS NULL AND l.kind = 'thread'").fetchall()
    conn.close()
    cards = {}
    for card_id, body, slug in rows:
        cards.setdefault(card_id, [body, set()])[1].add(slug)
    return cards


def thread_texts(content):
    """Each thread file's text by slug (its file stem)."""
    return {path.stem.lower(): path.read_text(encoding="utf-8")[:CARD_CHARS]
            for path in sorted((content / "Threads").glob("*.md"))}


def score(spec, cards, files, cache, seed=7):
    """(top1, top3, top1 with file, top3 with file, seconds to embed) for one model."""
    encode = embedder(spec, cache)
    ids = sorted(cards)
    started = time.monotonic()
    vectors = encode([cards[i][0][:CARD_CHARS] for i in ids])
    embed_seconds = time.monotonic() - started
    row = {card_id: index for index, card_id in enumerate(ids)}
    # Hold back a fifth of the cards; thread vectors come from the rest.
    shuffled = ids[:]
    random.Random(seed).shuffle(shuffled)
    held = shuffled[:int(len(ids) * HELD_OUT_SHARE)]
    train = shuffled[int(len(ids) * HELD_OUT_SHARE):]
    members = {}
    for card_id in train:
        for slug in cards[card_id][1]:
            members.setdefault(slug, []).append(row[card_id])
    slugs = sorted(members)
    means = numpy.stack([vectors[members[slug]].mean(axis=0) for slug in slugs])
    file_slugs = [slug for slug in slugs if slug in files]
    file_vectors = dict(zip(file_slugs, encode([files[slug] for slug in file_slugs])))
    with_file = numpy.stack([means[i] + file_vectors.get(slug, 0) * numpy.linalg.norm(means[i])
                             for i, slug in enumerate(slugs)])
    results = []
    for table in (means, with_file):
        table = table / numpy.linalg.norm(table, axis=1, keepdims=True)
        top1 = top3 = 0
        for card_id in held:
            order = numpy.argsort(-(table @ vectors[row[card_id]]))
            truth = cards[card_id][1]
            top1 += slugs[order[0]] in truth
            top3 += any(slugs[i] in truth for i in order[:3])
        results += [top1 / len(held), top3 / len(held)]
    return (*results, embed_seconds, len(held), len(slugs))


COLD_RUN = r'''
import sys, time
started = time.monotonic()
backend, name, cache = sys.argv[1], sys.argv[2], sys.argv[3]
if backend == "model2vec":
    from model2vec import StaticModel
    model = StaticModel.from_pretrained(name)
    model.encode(["he basically told me he's going to try to get a job"])
else:
    from fastembed import TextEmbedding
    model = TextEmbedding(model_name=name, cache_dir=cache)
    list(model.embed(["he basically told me he's going to try to get a job"]))
print(time.monotonic() - started)
'''


def cold_runs(spec, cache, times=3):
    """Wall-clock seconds for a fresh process to load the model and embed one message."""
    backend, name = spec.split(":", 1)
    seconds = []
    for _ in range(times):
        started = time.monotonic()
        subprocess.run([sys.executable, "-c", COLD_RUN, backend, name, cache],
                       check=True, capture_output=True, env={**os.environ, "HF_HUB_OFFLINE": "1"})
        seconds.append(time.monotonic() - started)
    return seconds


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--models", nargs="*", default=list(DEFAULT_MODELS))
    parser.add_argument("--db", default=os.environ.get("EXOCORTEX_DATA_DIR", ".") + "/exo.db")
    parser.add_argument("--content", default=os.environ.get("EXOCORTEX_CONTENT_DIR", "."))
    parser.add_argument("--cache", default=str(Path.home() / ".cache" / "exocortex-models"))
    args = parser.parse_args()
    cards = her_tagged_cards(args.db)
    files = thread_texts(Path(args.content))
    print(f"{len(cards)} tagged cards")
    print("model | top1 | top3 | top1+file | top3+file | embed all (s) | cold runs (s)")
    for spec in args.models:
        top1, top3, file1, file3, seconds, held, threads = score(spec, cards, files, args.cache)
        cold = cold_runs(spec, args.cache)
        print(f"{spec} | {top1:.3f} | {top3:.3f} | {file1:.3f} | {file3:.3f} | {seconds:.0f}"
              f" | {', '.join(f'{s:.2f}' for s in cold)}   ({held} held out, {threads} threads)",
              flush=True)


if __name__ == "__main__":
    # Put this run on the runtime map (runtime_sensor.py), same as the other
    # standalone scripts. The bake-off may run from a venv of its own, so the
    # app's folder is put on the path first.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import runtime_sensor
    runtime_sensor.attach()
    main()

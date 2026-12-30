#!/usr/bin/env python3
"""Replay her past messages through matching by meaning, to set its numbers.

**What this does, in plain English.** The context-on-mention hook uses meaning
three ways (tools/mention_context.py): it holds back a thread that only a busy
alias set off unless her message is among the thread's nearest
(MENTION_MEANING_RANK); it picks between two people who share a name when one
is nearer by MENTION_MEANING_MARGIN; and it loads threads no word named when
the similarity reaches MENTION_MEANING_THRESHOLD. This script runs every
message she sent in the sessions the tracker (`context_loads`) has seen
through those rules at several settings, and reports what each would have done.

**The answer key** is the card each message became: the app makes a card from
every message she sends, and the nightly tagger reads it in context and tags
its threads and people. A message is matched to its card by its words (the
same fingerprint loadrecord.py uses). So "tagged" below means the tagger agrees
the thread was what she was talking about. Its tags are not complete, so the
"untagged" counts are an upper bound on wrong loads.

**No peeking.** A thread's vector is built from its tagged cards, so a message
whose own card is one of them would find the thread trivially. Each message is
compared with the thread and person vectors built *without its own card*.

    meaning_replay.py              # the tables
    meaning_replay.py --examples   # also print sample messages (her words: keep out of commits)

It only reads: exo.db (read-only), the chat logs, the vault's names. Messages
without a card in `card_vectors` are embedded with the local model.

Prompt: "Read past context_loads mention rows and their messages from the chat
logs, and report what (a) would have held back, what (b) would have picked,
and what (c) would have added at several thresholds."
"""
import argparse
import importlib.util
import json
import sys
from contextlib import closing
from pathlib import Path

import numpy

SKELETON = Path(__file__).resolve().parents[1]
if str(SKELETON) not in sys.path:
    sys.path.insert(0, str(SKELETON))

import loadrecord  # noqa: E402
import semantic  # noqa: E402
import store  # noqa: E402

RANKS = (1, 2, 3, 5, 8)
MARGINS = (0.0, 0.02, 0.05, 0.08, 0.12)
THRESHOLDS = (0.35, 0.4, 0.45, 0.5, 0.55, 0.6, 0.65, 0.7)
MOST_BY_MEANING = 2


def _hook():
    spec = importlib.util.spec_from_file_location(
        "mention_context", SKELETON / "tools" / "mention_context.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def her_messages(conn, hook):
    """Every message she sent in the sessions the tracker has seen, as
    [{conv, text}] in log order. Off-the-record lines are skipped."""
    convs = [row[0] for row in conn.execute(
        "SELECT DISTINCT conv FROM context_loads WHERE source = 'mention' ORDER BY conv")]
    messages = []
    for conv in convs:
        try:
            lines = (store.DATA_DIR / "bot_chats" / f"{conv}.jsonl").read_text(
                encoding="utf-8").splitlines()
        except OSError:
            continue
        for raw in lines:
            try:
                line = json.loads(raw)
            except ValueError:
                continue
            if line.get("type") != "user" or line.get("off_record"):
                continue
            text = hook.owner_words(line.get("text") or "")
            if text.strip():
                messages.append({"conv": conv, "text": text})
    return messages


class Index:
    """Thread and person vectors, built the way scripts/meaning_index.py
    builds them, that can leave one card out."""

    def __init__(self, conn, names):
        model = semantic.model_name()
        self.cards = {card_id: semantic.from_blob(blob) for card_id, blob in conn.execute(
            "SELECT card_id, vector FROM card_vectors WHERE model = ?", (model,))}
        kinds = {entry["slug"]: entry["kind"] for entry in names}
        self.tags, self.sums = {}, {}
        for slug, card_id in conn.execute(
                "SELECT l.slug, cl.card_id FROM card_labels cl JOIN labels l ON l.id = cl.label_id"
                " WHERE cl.removed_at IS NULL"):
            if slug in kinds and card_id in self.cards:
                self.tags.setdefault(card_id, set()).add(slug)
                self.sums[slug] = self.sums.get(slug, 0) + self.cards[card_id]
        # A person's newest fact sheet is part of their vector.
        sheets = {}
        for slug, body in conn.execute("SELECT slug, body FROM person_sheets ORDER BY written_at, id"):
            sheets[slug] = body
        rows = conn.execute("SELECT slug, kind, vector FROM label_vectors WHERE model = ?"
                            " ORDER BY slug", (model,)).fetchall()
        self.slugs = [row[0] for row in rows]
        self.kind = [row[1] for row in rows]
        self.table = numpy.stack([semantic.from_blob(row[2]) for row in rows])
        self.position = {slug: position for position, slug in enumerate(self.slugs)}
        with_sheet = [slug for slug, kind in zip(self.slugs, self.kind)
                      if kind == "person" and slug in sheets]
        self.extra = dict(zip(with_sheet, semantic.embed([sheets[slug] for slug in with_sheet])))

    def scores(self, vector, card_id):
        """Similarity of `vector` to every slug, with `card_id` left out of
        the slugs it is tagged with."""
        scores = self.table @ vector
        own = self.cards.get(card_id)
        for slug in self.tags.get(card_id, ()) if own is not None else ():
            position = self.position.get(slug)
            if position is None:
                continue
            rest = self.sums[slug] - own
            parts = [semantic.unit(rest)] if numpy.linalg.norm(rest) > 1e-6 else []
            if slug in self.extra:
                parts.append(self.extra[slug])
            # A slug whose only card is this one has nothing left to compare with.
            scores[position] = float(semantic.unit(sum(parts)) @ vector) if parts else -1.0
        return scores


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--examples", action="store_true", help="print sample messages too")
    args = parser.parse_args()
    hook = _hook()
    names = hook.load_names()
    entries = {entry["slug"]: entry for entry in names}
    with closing(hook._read_only_connection()) as conn:
        messages = her_messages(conn, hook)
        index = Index(conn, names)
        by_words = {}
        for card_id, body in conn.execute(
                "SELECT id, body FROM cards WHERE who = 'B' AND deleted_at IS NULL"):
            mark = loadrecord.fingerprint(body)
            if mark:
                by_words.setdefault(mark, card_id)
    for message in messages:
        message["card"] = by_words.get(loadrecord.fingerprint(message["text"]))
    # Vectors: the card's when there is one, else the model's.
    missing = [m for m in messages if m["card"] not in index.cards]
    for start in range(0, len(missing), 256):
        batch = missing[start:start + 256]
        for message, vector in zip(batch, semantic.embed([m["text"] for m in batch])):
            message["vector"] = vector
    for message in messages:
        if "vector" not in message:
            message["vector"] = index.cards[message["card"]]
    with_card = sum(1 for m in messages if m["card"])
    print(f"{len(messages)} messages in {len({m['conv'] for m in messages})} sessions;"
          f" {with_card} matched to their card (the answer key).\n")

    thread_rows = [i for i, kind in enumerate(index.kind) if kind == "thread"]
    busy_report, shared_report, added = [], [], []
    for message in messages:
        scores = index.scores(message["vector"], message["card"])
        tags = index.tags.get(message["card"], set()) if message["card"] else None
        ranked = sorted(((float(scores[i]), index.slugs[i]) for i in thread_rows), reverse=True)
        rank = {slug: position + 1 for position, (_, slug) in enumerate(ranked)}
        everyone = hook.find_mentions(message["text"], names)
        named = {entry["slug"] for entry, _ in everyone}
        # (a) threads set off only by a busy word.
        for entry, matched in everyone:
            if entry["kind"] == "thread" and entry.get("busy") \
                    and not hook._named_strongly(entry, message["text"]):
                busy_report.append({"message": message, "slug": entry["slug"], "word": matched,
                                    "rank": rank.get(entry["slug"]),
                                    "truth": None if tags is None else entry["slug"] in tags})
        # (b) people who share the word.
        for group in hook.shared_name_groups(everyone):
            people = [entry for entry, _ in group]
            values = [float(scores[index.position[e["slug"]]]) if e["slug"] in index.position
                      else None for e in people]
            if any(value is None for value in values):
                continue
            order = sorted(range(len(people)), key=lambda i: -values[i])
            truth = None
            if tags is not None:
                tagged = [e["slug"] for e in people if e["slug"] in tags]
                truth = tagged[0] if len(tagged) == 1 else None
            shared_report.append({"margin": values[order[0]] - values[order[1]],
                                  "pick": people[order[0]]["slug"], "truth": truth})
        # (c) threads no word named.
        candidates = [(score, slug) for score, slug in ranked if slug not in named][:MOST_BY_MEANING]
        for score, slug in candidates:
            added.append({"message": message, "slug": slug, "score": score,
                          "words": len(message["text"].split()),
                          "truth": None if tags is None else slug in tags})

    print("(a) Threads set off only by a busy word, held back unless among the N nearest.")
    busy = sorted({(e["name"], ", ".join(e["busy"])) for e in names if e.get("busy")})
    print("    Busy words: " + "; ".join(f"{name}: {words}" for name, words in busy))
    print("    N | kept, tagged | kept, untagged | held, tagged | held, untagged | held, no card")
    for limit in RANKS:
        cells = {}
        for row in busy_report:
            kept = row["rank"] is None or row["rank"] <= limit
            key = ("kept" if kept else "held", row["truth"])
            cells[key] = cells.get(key, 0) + 1
        print(f"    {limit} | {cells.get(('kept', True), 0)} | {cells.get(('kept', False), 0)}"
              f" | {cells.get(('held', True), 0)} | {cells.get(('held', False), 0)}"
              f" | {cells.get(('held', None), 0)}")

    print("\n(b) People sharing a name, picked by meaning when one is nearer by the margin.")
    print(f"    {len(shared_report)} shared-name moments, {sum(1 for r in shared_report if r['truth'])}"
          " with one of them tagged on the card.")
    print("    margin | picked | right | wrong | sent on to the judge")
    for margin in MARGINS:
        picked = [r for r in shared_report if r["margin"] >= margin]
        right = sum(1 for r in picked if r["truth"] and r["pick"] == r["truth"])
        wrong = sum(1 for r in picked if r["truth"] and r["pick"] != r["truth"])
        print(f"    {margin:.2f} | {len(picked)} | {right} | {wrong} | {len(shared_report) - len(picked)}")

    print(f"\n(c) Threads no word named, loaded at or above the threshold (at most"
          f" {MOST_BY_MEANING} a message; once per session).")
    print("    threshold | messages adding one | loads (once per session) | tagged | untagged"
          " | no card | from messages under 4 words")
    for threshold in THRESHOLDS:
        over = [row for row in added if row["score"] >= threshold]
        seen, once = set(), []
        for row in over:
            key = (row["message"]["conv"], row["slug"])
            if key not in seen:
                seen.add(key)
                once.append(row)
        print(f"    {threshold:.2f} | {len({id(r['message']) for r in over})} | {len(once)}"
              f" | {sum(1 for r in once if r['truth'])} | {sum(1 for r in once if r['truth'] is False)}"
              f" | {sum(1 for r in once if r['truth'] is None)}"
              f" | {sum(1 for r in once if r['words'] < 4)}")

    if args.examples:
        print("\nExamples (her words — keep out of commits):")
        for row in sorted(busy_report, key=lambda r: -(r["rank"] or 0))[:15]:
            print(f"  (a) rank {row['rank']} {row['slug']} [{row['word']}] tagged={row['truth']}:"
                  f" {row['message']['text'][:140]!r}")
        for row in sorted(added, key=lambda r: -r["score"])[:25]:
            print(f"  (c) {row['score']:.2f} {row['slug']} tagged={row['truth']}:"
                  f" {row['message']['text'][:140]!r}")


if __name__ == "__main__":
    import runtime_sensor
    runtime_sensor.attach()
    main()

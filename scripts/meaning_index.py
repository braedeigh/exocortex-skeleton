#!/usr/bin/env python3
"""The nightly meaning index: a vector for every card of hers, and one per thread and person.

**What this does, in plain English.** The context-on-mention hook compares her
message with each thread and person by meaning (semantic.py). It can't afford
to read thousands of card vectors on every message, so this script does the
heavy part once a night, after thread tending has tagged the day's cards:

1. **Cards.** Every card of hers (`who = 'B'`, not deleted, not the summary the
   harness writes when a chat runs long) gets a vector in `card_vectors`. Only
   new cards and cards whose words changed are embedded again; a card that was
   deleted loses its row.
2. **Threads and people.** Each thread's vector is the average of the vectors
   of the cards that wear its label now (a live `card_labels` row — a tag taken
   off no longer counts). A thread with no tagged cards yet is read from its
   file instead. Retired threads are built like any other, including those in
   the older Threads-Retired/ folder retired within about six months. Each person's
   vector is the average of their tagged cards, plus their newest fact sheet
   (`person_sheets`) when they have one. Which labels are threads and which
   are people is read from the vault: a thread file in `Threads/`, a person
   file in `people/`, the same names the hook listens for. These go in
   `label_vectors`, replaced all at once.

The thread's file is not mixed into a thread that has cards: in the bake-off
(scripts/meaning_bakeoff.py) adding it made the right thread come first less
often (48% → 46% for this model).

    meaning_index.py            # bring the index up to date
    meaning_index.py --fetch    # download the model first, if it isn't here

Run by personal/scripts/cricket_swarm.sh right after thread tending. Writes
only the two vector tables in exo.db.

Prompt: "Add a nightly script, run after thread tending, that embeds new or
changed cards of hers. It also builds one vector per thread (the mean of its
live tagged cards' vectors) and one per person (their tagged cards plus their
newest fact sheet)."
"""
import argparse
import sys
from datetime import datetime
from pathlib import Path

SKELETON = Path(__file__).resolve().parents[1]
if str(SKELETON) not in sys.path:
    sys.path.insert(0, str(SKELETON))

import semantic  # noqa: E402
import sqlstore  # noqa: E402
import store  # noqa: E402

# How a long chat's harness-written summary begins: not her words, skipped
# (the same test as matching_cards in tools/mention_context.py).
COMPACTION_SUMMARY = "This session is being continued from a previous conversation"
BATCH = 128


def her_cards(conn):
    """Her cards as {id: body}."""
    return dict(conn.execute(
        "SELECT id, body FROM cards WHERE who = 'B' AND deleted_at IS NULL"
        " AND body NOT LIKE ?", (COMPACTION_SUMMARY + "%",)))


def update_card_vectors(conn, model=None):
    """Embed the cards that are new or changed, drop the ones gone. Returns
    (embedded, dropped)."""
    model = model or semantic.model_name()
    cards = her_cards(conn)
    have = dict(conn.execute("SELECT card_id, fingerprint FROM card_vectors WHERE model = ?",
                             (model,)))
    todo = [card_id for card_id, body in sorted(cards.items())
            if have.get(card_id) != semantic.fingerprint(body)]
    # Embed in batches, committing each, so a long first run keeps its progress.
    for start in range(0, len(todo), BATCH):
        ids = todo[start:start + BATCH]
        vectors = semantic.embed([cards[card_id] for card_id in ids])
        now = datetime.now().isoformat(timespec="seconds")
        sqlstore.begin_immediate(conn)
        conn.executemany(
            "INSERT OR REPLACE INTO card_vectors (card_id, model, fingerprint, vector, embedded_at)"
            " VALUES (?, ?, ?, ?, ?)",
            [(card_id, model, semantic.fingerprint(cards[card_id]), semantic.to_blob(vector), now)
             for card_id, vector in zip(ids, vectors)])
        conn.execute("COMMIT")
    gone = [card_id for card_id in have if card_id not in cards]
    sqlstore.begin_immediate(conn)
    conn.executemany("DELETE FROM card_vectors WHERE card_id = ? AND model = ?",
                     [(card_id, model) for card_id in gone])
    conn.execute("COMMIT")
    return len(todo), len(gone)


def _thread_files():
    """Each thread file's text by slug, for threads that have no tagged cards.
    The threads are the ones the hook listens for (`heard_threads` in
    tools/mention_context.py): all of Threads/, and the Threads-Retired/ ones
    retired within config.MENTION_RETIRED_DAYS."""
    from datetime import date, timedelta

    import config
    from routes import threads
    since = (date.today() - timedelta(days=config.MENTION_RETIRED_DAYS)).isoformat()
    out = {}
    for slug, thread in {**threads.recently_retired(since), **threads.threads_index()}.items():
        words = [thread["name"], ", ".join(thread.get("aliases") or []),
                 thread.get("charter") or ""]
        words += [card["text"] for card in thread.get("cards") or []]
        out[slug] = "\n".join(word for word in words if word)
    return out


def _newest_sheets(conn):
    """Each person's newest fact sheet by slug."""
    sheets = {}
    for slug, body in conn.execute(
            "SELECT slug, body FROM person_sheets ORDER BY written_at, id"):
        sheets[slug] = body
    return sheets


def build_label_vectors(conn, model=None):
    """Rebuild every thread's and person's vector. Returns {kind: count}."""
    model = model or semantic.model_name()
    vectors = {card_id: semantic.from_blob(blob) for card_id, blob in conn.execute(
        "SELECT card_id, vector FROM card_vectors WHERE model = ?", (model,))}
    # Which slugs are threads and people comes from the vault's files, the
    # same names the hook listens for; a label is matched to them by slug.
    files = _thread_files()
    people = {path.stem for path in (store.CONTENT_DIR / "people").glob("*.md")}
    kinds = {**{slug: "person" for slug in people}, **{slug: "thread" for slug in files}}
    members = {}
    for slug, card_id in conn.execute(
            "SELECT l.slug, cl.card_id FROM card_labels cl"
            " JOIN labels l ON l.id = cl.label_id WHERE cl.removed_at IS NULL"):
        if card_id in vectors and slug in kinds:
            members.setdefault((slug, kinds[slug]), []).append(vectors[card_id])
    sheets = {slug: body for slug, body in _newest_sheets(conn).items() if slug in people}
    # The texts that stand in for, or add to, the cards: a thread's file when
    # it has no cards, a person's newest sheet always.
    extra = {(slug, "thread"): ("file", text) for slug, text in files.items()
             if (slug, "thread") not in members}
    extra.update({(slug, "person"): ("sheet", body) for slug, body in sheets.items()})
    keys = sorted(extra)
    extra_vectors = dict(zip(keys, semantic.embed([extra[key][1] for key in keys])))
    rows = []
    now = datetime.now().isoformat(timespec="seconds")
    for key in sorted(set(members) | set(extra)):
        slug, kind = key
        parts = []
        if key in members:
            parts.append(semantic.unit(sum(members[key]) / len(members[key])))
        if key in extra_vectors:
            parts.append(extra_vectors[key])
        vector = semantic.unit(sum(parts))
        rows.append((slug, kind, model, semantic.to_blob(vector), len(members.get(key, ())),
                     extra[key][0] if key in extra else None, now))
    # Replace the whole set at once, so the hook never reads half a rebuild.
    sqlstore.begin_immediate(conn)
    conn.execute("DELETE FROM label_vectors WHERE model = ?", (model,))
    conn.executemany(
        "INSERT INTO label_vectors (slug, kind, model, vector, cards, extra, built_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
    conn.execute("COMMIT")
    counts = {}
    for row in rows:
        counts[row[1]] = counts.get(row[1], 0) + 1
    return counts


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--fetch", action="store_true", help="download the model if missing")
    args = parser.parse_args(argv)
    if args.fetch:
        semantic.fetch_model()
    if not semantic.model_ready():
        print(f"meaning index: no model at {semantic.model_dir()} (run with --fetch)")
        return 1
    conn = sqlstore.open_db()
    try:
        embedded, dropped = update_card_vectors(conn)
        counts = build_label_vectors(conn)
    finally:
        conn.close()
    print(f"meaning index ({semantic.model_name()}, {store.DATA_DIR}): {embedded} cards embedded,"
          f" {dropped} dropped; {counts.get('thread', 0)} threads,"
          f" {counts.get('person', 0)} people")
    return 0


if __name__ == "__main__":
    import runtime_sensor
    runtime_sensor.attach()
    sys.exit(main())

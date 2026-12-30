#!/usr/bin/env python3
"""The alias list: every thread and person, and the words that load them.

**What this does, in plain English.** The context-on-mention hook
(`tools/mention_context.py`) hands a session the owner's journal cards about a
thread or person the first time she uses one of its words: the name, or an
alias filed in its vault file. Some aliases are ordinary words, so an ordinary
sentence can load a thread nobody meant. This script writes the whole list out
as one markdown page for her to review: each thread and person, every word that
counts as naming it, how many of her cards contain that word, and how many
times it has actually set off a load. Words a person can't be trusted for on a
bare match (namerisk.py's "weak" and "shared") are marked, and so are a
thread's **busy** words (the same test): those load the thread only when her
message is also near it in meaning, and the times one was held back are counted.

    scripts/mention_aliases.py                       # print the page
    scripts/mention_aliases.py --out <vault>/docs/mention-aliases.md

It only reads: the names come through the hook's own loader (the vault's
`people/` and `Threads/` files), the counts from exo.db (`cards_fts`, `cards`,
`context_loads`).

Prompt: "Just make a list of all the aliases somewhere with their threads so
I can review them. Eventually we will put in semantic vectoring."
"""
import argparse
import importlib.util
import re
import sys
from contextlib import closing
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import store  # noqa: E402

# A word in at least this many of her cards goes in the "look at these first" table.
BUSY_CARDS = 20


def _hook():
    """The hook module, loaded from its file (tools/ is not a package)."""
    spec = importlib.util.spec_from_file_location(
        "mention_context", ROOT / "tools" / "mention_context.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Count the cards that use a word: the word index narrows, the whole-word
# pattern confirms, because the index folds word endings ("men" finds "man").
def card_hits(conn, term):
    query = '"' + term.replace('"', '""') + '"'
    pattern = re.compile(r"\b" + re.escape(term) + r"\b", re.IGNORECASE)
    try:
        rows = conn.execute(
            "SELECT body FROM cards WHERE who = 'B' AND deleted_at IS NULL"
            " AND id IN (SELECT card_id FROM cards_fts WHERE cards_fts MATCH ?)",
            (query,)).fetchall()
    except Exception:
        return None
    return sum(1 for row in rows if pattern.search(row[0] or ""))


# Count the loads each word has set off, and the times meaning held one back,
# from the context tracker: ({(key, word): loads}, {(key, word): held back}).
def load_counts(conn):
    counts, held = {}, {}
    try:
        rows = conn.execute(
            "SELECT kind, slug, lower(matched), outcome = 'held back', count(*) FROM context_loads"
            " WHERE source = 'mention' GROUP BY 1, 2, 3, 4").fetchall()
    except Exception:
        return counts, held
    for kind, slug, matched, was_held, count in rows:
        (held if was_held else counts)[(f"{kind}:{slug}", matched)] = count
    return counts, held


def render(names, conn):
    loads, held = load_counts(conn)
    lines = [
        "# Mention aliases — review list",
        "",
        f"Generated {date.today().isoformat()} by `skeleton/scripts/mention_aliases.py`."
        " Regenerate it rather than editing it: the words live in each thread's"
        " or person's own file (its aliases line).",
        "",
        "Each word below loads its thread or person into a Personal or Keeper session"
        " the first time she uses it. **cards** = how many of her cards contain the"
        " word; **loads** = how many times it has set off a load so far. A word with"
        " many cards is probably an ordinary word.",
        "",
        "Threads match every word whole, in any case. A thread's words marked **busy**"
        " (an ordinary word the tagger rarely tags it on) load it only when her message"
        " is also near the thread in meaning; **held** = how many times one was held"
        " back. People's words marked **weak** (an ordinary word the tagger rarely"
        " tags) only count when written capitalised mid-sentence; **shared** (two"
        " people list it) are settled by meaning, then a small model, to pick which"
        " person. Loads by meaning, with no word, show in the tracker as `~meaning`.",
        "",
    ]
    # Look at these first: the words in the most cards, which are the likeliest
    # ordinary words. Counted once here and reused by the full list below.
    hits = {(entry["key"], term): card_hits(conn, term)
            for entry in names for term in entry["terms"]}
    busiest = sorted(((count, entry, term) for entry in names for term in entry["terms"]
                      if (count := hits[(entry["key"], term)]) and count >= BUSY_CARDS),
                     key=lambda item: -item[0])
    lines += [f"## Look at these first: words in {BUSY_CARDS}+ cards ({len(busiest)})", "",
              "| word | belongs to | cards | loads |", "|---|---|---:|---:|"]
    for count, entry, term in busiest:
        fired = loads.get((entry["key"], term.lower()), 0)
        lines.append(f"| {term} | {entry['name']} ({entry['kind']}) | {count} | {fired} |")
    lines.append("")
    for kind, title in (("thread", "Threads"), ("person", "People")):
        group = sorted((n for n in names if n["kind"] == kind), key=lambda n: n["name"].lower())
        lines += [f"## {title} ({len(group)})", ""]
        for entry in group:
            lines.append(f"### {entry['name']}  ·  `{entry['file']}`")
            lines.append("")
            lines.append("| word | cards | loads | note |")
            lines.append("|---|---:|---:|---|")
            weak = {t.lower() for t in entry.get("weak") or []}
            shared = {t.lower() for t in entry.get("shared") or []}
            busy = {t.lower() for t in entry.get("busy") or []}
            for term in entry["terms"]:
                count = hits[(entry["key"], term)]
                fired = loads.get((entry["key"], term.lower()), 0)
                held_back = held.get((entry["key"], term.lower()), 0)
                note = ", ".join(label for label, flagged in
                                 (("weak", term.lower() in weak),
                                  ("shared", term.lower() in shared),
                                  ("busy", term.lower() in busy)) if flagged)
                if held_back:
                    note += f" (held {held_back})"
                lines.append(f"| {term} | {'?' if count is None else count} | {fired} | {note} |")
            lines.append("")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", help="write the page here instead of printing it")
    args = parser.parse_args()
    hook = _hook()
    names = hook.load_names()
    with closing(hook._read_only_connection()) as conn:
        page = render(names, conn)
    if args.out:
        Path(args.out).write_text(page + "\n", encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(page)


if __name__ == "__main__":
    # Put this run on the runtime map (runtime_sensor.py), same as the other
    # standalone scripts.
    import runtime_sensor
    runtime_sensor.attach()
    main()

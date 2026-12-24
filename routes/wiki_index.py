"""The journal's index — every thread and every person on one page, wiki-style.

**What this does, in plain English.** The journal has two kinds of page: a
*thread* (a topic or storyline, `Threads/<slug>.md`) and a *person*
(`people/<slug>.md`). This file answers one question for the Wiki page
(`frontend/src/features/wiki/`): "what pages are there, and how do they hang
together?" It returns

  - `fronts` — the life fronts in `fronts.json` order, each holding the threads
    whose FIRST listed front it is (a thread appears once, under its main
    front; its other fronts ride along as `also`). Threads with no front, or a
    front that isn't in the vocabulary, land in a last group with id `""`.
  - under each thread, the `people` who appear in it — a person "appears in" a
    thread when at least one journal card wears both labels — most cards first.
  - `people` — everyone with a people file or a labelled card, A to Z, each
    with their card count and the threads they appear in.

Nothing is stored and nothing is written: it is derived per request from the
thread and people files plus one read of `card_labels` (live rows on live
cards only — a label taken off, or a deleted card, doesn't count).

Touches: routes/threads.py (the thread files), routes/entities.py (the people
files), fronts.json through store.py, exo.db through sqlstore.py.

Prompt: "help me decide on a wiki style organization of all of the things in
[the journal]" → her picks: page types are person and thread for now, fronts
group them, each thread is one page; "Build a small index page in the app".
"""
from flask import jsonify

import sqlstore
import store
from routes import entities, threads

# Every label on every card: one row per card-and-label. Live labels on live
# cards only.
CARD_LABELS_SQL = """
    SELECT cl.card_id, l.slug, l.kind, l.name
    FROM card_labels cl
    JOIN labels l ON l.id = cl.label_id
    JOIN cards c ON c.id = cl.card_id
    WHERE cl.removed_at IS NULL AND c.deleted_at IS NULL
"""


def _labels_by_card():
    """Read which labels each card wears out of exo.db: {card_id: [slug, ...]},
    plus the name of every label the database files as a person."""
    conn = sqlstore.open_db()
    try:
        rows = list(conn.execute(CARD_LABELS_SQL))
    finally:
        conn.close()
    by_card = {}
    person_label_names = {}
    for card_id, slug, kind, name in rows:
        by_card.setdefault(card_id, []).append(slug)
        if kind == "person":
            person_label_names[slug] = name or slug
    return by_card, person_label_names


def _people_by_file():
    """Every people file, keyed by its file name (`jay-lasker.md` -> `jay-lasker`).
    That is the slug a card's person label uses, so the two line up; the
    first-name keys of `entities.people_index()` would fold jay and jay-lasker
    into one."""
    folder = entities._vault() / entities.PEOPLE_DIR
    if not folder.exists():
        return {}
    return {path.stem.lower(): entities._parse_person(path) for path in sorted(folder.glob("*.md"))}


def build_index():
    """Put the whole index together — see the top of this file for its shape."""
    thread_files = threads.threads_index()
    people_files = _people_by_file()
    vocabulary = store.read("fronts.json", {"fronts": []}).get("fronts", [])
    labels_by_card, person_label_names = _labels_by_card()

    # Name every person once. The people file's own name wins; a person who
    # only exists as a label (no file yet) keeps the label's name.
    person_names = {slug: person["name"] for slug, person in people_files.items()}
    for slug, name in person_label_names.items():
        person_names.setdefault(slug, name)

    # Count cards. A label is a thread when a thread file has its name and a
    # person when a people file (or a person label) does — the files decide,
    # because the kind stored on a label is only a guess made the first time
    # it was used. A card wearing a person and a thread counts once for the
    # pair.
    thread_cards = {}
    person_cards = {}
    shared_cards = {}
    for slugs in labels_by_card.values():
        card_threads = [slug for slug in slugs if slug in thread_files]
        card_people = [slug for slug in slugs if slug in person_names and slug not in thread_files]
        for slug in card_threads:
            thread_cards[slug] = thread_cards.get(slug, 0) + 1
        for slug in card_people:
            person_cards[slug] = person_cards.get(slug, 0) + 1
            for thread in card_threads:
                shared_cards[(slug, thread)] = shared_cards.get((slug, thread), 0) + 1

    # Sort the shared-card pairs into both directions: who is in each thread,
    # and which threads each person is in.
    people_in_thread = {}
    threads_of_person = {}
    for (person, thread), cards in shared_cards.items():
        people_in_thread.setdefault(thread, []).append(
            {"slug": person, "name": person_names[person], "cards": cards})
        threads_of_person.setdefault(person, []).append(
            {"slug": thread, "name": thread_files[thread]["name"], "cards": cards})
    most_cards_first = lambda entry: (-entry["cards"], entry["name"].lower())
    for entries in list(people_in_thread.values()) + list(threads_of_person.values()):
        entries.sort(key=most_cards_first)

    # File each thread under its first front. Anything whose first front isn't
    # in the vocabulary (or that has none) goes to the "" group, so no thread
    # can fall off the page.
    known_fronts = {front["id"] for front in vocabulary}
    grouped = {front["id"]: [] for front in vocabulary}
    grouped[""] = []
    for slug, thread in thread_files.items():
        fronts = [front for front in thread.get("fronts", []) if front]
        main_front = fronts[0] if fronts and fronts[0] in known_fronts else ""
        grouped[main_front].append({
            "slug": slug,
            "name": thread["name"],
            "status": thread.get("status") or "",
            "cards": thread_cards.get(slug, 0),
            "also": fronts[1:] if main_front else fronts,
            "people": people_in_thread.get(slug, []),
        })
    front_groups = []
    for front in vocabulary + [{"id": "", "name": "No front"}]:
        entries = sorted(grouped[front["id"]], key=most_cards_first)
        if front["id"] == "" and not entries:
            continue
        front_groups.append({
            "id": front["id"], "name": front["name"],
            "cards": sum(entry["cards"] for entry in entries),
            "threads": entries,
        })

    people = [{
        "slug": slug,
        "name": name,
        "cards": person_cards.get(slug, 0),
        "threads": threads_of_person.get(slug, []),
    } for slug, name in person_names.items()]
    people.sort(key=lambda person: person["name"].lower())

    return {"fronts": front_groups, "people": people}


def register(app):
    @app.route("/api/wiki/index")
    def wiki_index():
        """Every thread grouped by front, and every person A to Z."""
        return jsonify(build_index())

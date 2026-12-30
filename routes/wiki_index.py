"""The journal's wiki — an article about the owner, and an index of every page.

**What this does, in plain English.** The journal has two kinds of page: a
*thread* (a topic or storyline, `Threads/<slug>.md`) and a *person*
(`people/<slug>.md`). On top of them sits one written article about the owner
herself, the wiki's front page, the way an encyclopedia opens on a subject and
links out to everything under it. This file feeds the Wiki pages
(`frontend/src/features/wiki/`) with one read, GET /api/wiki/index:

  - `article` — the front-page article, read from `wiki/me.md` in the content
    folder: a title, opening paragraphs, and sections. A section may name the
    fronts it covers (a `Fronts: health, appearance` line under its heading),
    and the page lists those fronts' threads beneath it. Inside the prose,
    `[[slug]]` or `[[slug|words]]` is a link to a thread or person; `links`
    says which each one is, so the page knows where to send a tap. `updated`
    is the day its words last changed and `checked` the day it was last
    looked over for out-of-date facts (both from the file's own header).
    `null` when the file doesn't exist yet.
  - `fronts` — the life fronts in `fronts.json` order, each holding the threads
    whose FIRST listed front it is (a thread appears once, under its main
    front; its other fronts ride along as `also`). Threads with no front, or a
    front that isn't in the vocabulary, land in a last group with id `""`.
    Each thread carries its newest summary, its parent threads, and the
    `people` who appear in it — a person "appears in" a thread when at least
    one journal card wears both labels — most cards first.
  - `people` — everyone with a people file or a labelled card, A to Z, each
    with their card count and the threads they appear in.
  - `cards` and `since` — how many live cards the journal holds and the day of
    the first one, for the article's fact box.

Nothing is stored and nothing is written: it is derived per request from the
article, thread and people files plus reads of `card_labels` (live rows on live
cards only — a label taken off, or a deleted card, doesn't count) and
`thread_summaries`.

The article file is the owner's own content, so it lives in the vault, never
in this repo. This file only reads it; keeping it current is the install's
own business (a scheduled helper, or the owner's hand).

Touches: routes/threads.py (the thread files), routes/entities.py (the people
files and the frontmatter reader), fronts.json through store.py, exo.db
through sqlstore.py.

Prompts: "help me decide on a wiki style organization of all of the things in
[the journal]" → page types are person and thread, fronts group them → "Build
a small index page in the app" → "I want it to be like Wikipedia. A summary of
me, and then links to other pages ... All nested like Wikipedia would be."
"""
import re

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


# The newest summary written of each thread, one row per thread.
NEWEST_SUMMARIES_SQL = """
    SELECT slug, body FROM thread_summaries
    WHERE id IN (SELECT MAX(id) FROM thread_summaries GROUP BY slug)
"""

# How many live cards there are, and when the first one was said.
JOURNAL_SPAN_SQL = "SELECT COUNT(*), MIN(said_at) FROM cards WHERE deleted_at IS NULL"

# Where the front-page article lives, inside the content folder.
ARTICLE_FILE = "wiki/me.md"
# `[[slug]]` or `[[slug|words to show]]` — a link written into the article.
WIKI_LINK = re.compile(r"\[\[([^\]|]+)(?:\|[^\]]*)?\]\]")
# The optional line under a section heading naming the fronts it covers.
FRONTS_LINE = re.compile(r"^fronts:\s*(.*)$", re.IGNORECASE)


def _summaries_and_span():
    """Read each thread's newest summary, and the journal's size and first day."""
    conn = sqlstore.open_db()
    try:
        summaries = {slug: body for slug, body in conn.execute(NEWEST_SUMMARIES_SQL)}
        cards, first_said = conn.execute(JOURNAL_SPAN_SQL).fetchone()
    finally:
        conn.close()
    return summaries, cards or 0, (first_said or "")[:10]


def _paragraphs(lines):
    """Lines of text -> paragraphs: blank lines separate them, and a paragraph
    broken across several lines is joined back into one."""
    paragraphs, current = [], []
    for line in lines + [""]:
        if line.strip():
            current.append(line.strip())
        elif current:
            paragraphs.append(" ".join(current))
            current = []
    return paragraphs


def read_article(thread_files, person_names):
    """Read the front-page article into the shape the page draws, or None when
    there is no article file. Every `[[slug]]` in it is looked up: a thread
    file makes it a thread link, a known person a person link, and anything
    else is left out of `links`, so the page shows it as plain words rather
    than a link that goes nowhere."""
    path = entities._vault() / ARTICLE_FILE
    if not path.exists():
        return None
    meta, body = entities._parse_frontmatter(path.read_text(encoding="utf-8"))

    # Cut the text at each `## Heading`. What comes before the first heading
    # is the opening; each heading starts a section.
    lead_lines, sections = [], []
    for line in body.splitlines():
        if line.startswith("## "):
            sections.append({"heading": line[3:].strip(), "fronts": [], "lines": []})
        elif not sections:
            lead_lines.append(line)
        else:
            section = sections[-1]
            fronts_line = FRONTS_LINE.match(line.strip())
            if fronts_line and not section["lines"] and not section["fronts"]:
                section["fronts"] = [front.strip() for front in fronts_line.group(1).split(",")
                                     if front.strip()]
            else:
                section["lines"].append(line)

    links = {}
    for slug in WIKI_LINK.findall(body):
        slug = slug.strip().lower()
        if slug in thread_files:
            links[slug] = {"kind": "thread", "name": thread_files[slug]["name"]}
        elif slug in person_names:
            links[slug] = {"kind": "person", "name": person_names[slug]}

    return {
        "title": str(meta.get("title") or "").strip(),
        "updated": str(meta.get("updated") or "").strip(),
        "checked": str(meta.get("checked") or "").strip(),
        "lead": _paragraphs(lead_lines),
        "sections": [{"heading": section["heading"], "fronts": section["fronts"],
                      "paragraphs": _paragraphs(section["lines"])} for section in sections],
        "links": links,
    }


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
    summaries, card_total, first_day = _summaries_and_span()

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
            "parents": [parent for parent in thread.get("parents", []) if parent in thread_files],
            "summary": summaries.get(slug, ""),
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

    return {
        "article": read_article(thread_files, person_names),
        "fronts": front_groups,
        "people": people,
        "cards": card_total,
        "since": first_day,
    }


def register(app):
    @app.route("/api/wiki/index")
    def wiki_index():
        """The front-page article, every thread grouped by front, and every person A to Z."""
        return jsonify(build_index())

#!/usr/bin/env python3
"""Assemble the Keeper's boot package — the files a new Keeper would otherwise
hunt for and read one by one — and print it as one markdown document.

**What this does, in plain English.** A Keeper wakes with no memory. It used
to be told "read these files" and then find them itself, which meant guessing
paths, skipping things, and hand-carrying upcoming dates from one Keeper's
diary to the next. This script reads the list of what to load from a small
manifest in the owner's data folder, gathers it in a fixed order — the
standing rules first, then the recent journal, then a generated **Coming up**
section last — and prints the lot. `/journalstart` (and the 3 AM rollover) put
that output straight into the Keeper's first prompt.

**Four kinds of section.** The manifest is `keeper_boot.json` in the data
dir. Its shape:

    {"root": "../content",            # optional; where paths start (relative
                                      #   to the data dir). Default: CONTENT_DIR
     "sections": [
       {"title": "How to be", "files": ["CLAUDE.md", "PROTOCOLS.md"]},
       {"title": "The journal", "journal": true,
        "weekly_dir": "Journal/Weekly",
        "monthly_dir": "Journal/Monthly", "months": 6,
        "warn_chars": 150000, "dir": "Journal/Daily", "glob": "*.md", "last": 14},
       {"title": "Sunday", "files": ["SUNDAY.md"], "weekday": "sunday"}
     ]}

  - `files` — named files, read from disk as they are. With `"heading":
    "At a glance"`, only that `## ` section of each file is loaded (up to the
    next `## ` heading), with a line naming the file the rest is in.
  - `dir` + `glob` + `last` — the newest N files of a folder. With
    `"source": "database"` the folder is first copied into the `journal_pages`
    table (pagestore.py) and the pages are loaded from there; the files stay
    the truth and whatever writes them keeps writing them.
  - `"journal": true` — the journal, each stretch of time held exactly once
    (the rule is `journal_coverage()` below; docs/keeper-boot.md says why).
    This week and last week come card by card; the rest of this month and
    last month come as their weekly summaries, until last month's paragraph
    is written; behind that, up to `months` short monthly paragraphs. A week
    or month whose summary isn't written yet stays at the finer step until
    it is. A size limit never cuts days out: past `warn_chars`
    the package says so instead. If the database can't be read, the section
    falls back to the newest `last` day files.
  - `"cards": true` — the older rule: recent days from the cards, newest
    first until `budget_chars` is used up, never fewer than `min_days`. It
    knows nothing about weeklies, so beside a weeklies section it holds some
    weeks twice; kept for manifests that still name it.

Each day is laid out exactly like its day file (the same renderer,
tools/stream/stream.py) with one addition: every line carries its card id.

No manifest → a default list that matches a fresh install's content scaffold,
so the skeleton works out of the box and carries nothing personal.

It never crashes a wake: a missing file, an unreadable manifest, or any other
fault becomes a plain note inside the output, not an error.

Touches: `store.py` (DATA_DIR / CONTENT_DIR), exo.db's journal tables
(`cards`, `card_links`), `pagestore.py` (the journal pages' database mirror), `tools/stream/stream.py` (the day
renderer), `comingup.py` (the Coming up block), `loadrecord.py` (through its
caller), `claude-commands/journalstart.md` and `scripts/keeper_rollover.py`
(its two callers), `tests/test_boot_context.py`.

Prompt that produced this: "instead of asking Claude to find and read the
files, I automatically inject them into the prompt from my records, either
from the sql or the markdown." / "Tell the keeper they can read more stuff
beyond the boundary of the injection." / "I'm wanting to load you from the
database instead, so that I can load more context that doesn't overlap."
/ "Each week counts once: this week and last week as days, every earlier week
as its weekly summary, never both, never neither. A week switches to its
summary only once the summary exists. Behind the weeklies, a short paragraph
per month, back six months."
"""
import argparse
import json
import os
import re
import sys
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pagestore  # noqa: E402
import store  # noqa: E402

MANIFEST_NAME = "keeper_boot.json"
DEFAULT_MAX_CHARS = 40000
# A cards section with no `budget_chars` loads about this much journal.
DEFAULT_CARD_BUDGET = 60000
DEFAULT_MIN_DAYS = 3
# However large the budget, a cards section never looks further back than this.
MOST_DAYS = 120
# However many weekly summaries are missing, a journal section never holds
# more than this many weeks back as days or summaries.
MOST_WEEKS = 26
# Past this much text a journal section says it is large (it never cuts).
DEFAULT_WARN_CHARS = 150000
WEEKLY_NAME = re.compile(r"^(\d{4})-W(\d{2})\.md$")
MONTHLY_NAME = re.compile(r"^(\d{4})-(\d{2})\.md$")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday",
            "saturday", "sunday")

# The fresh-install list: what the content scaffold's seed keeper reads.
DEFAULT_MANIFEST = {
    "sections": [
        {"title": "How to be", "files": ["CLAUDE.md"]},
        {"title": "The journal", "journal": True, "weekly_dir": "Journal/Weekly",
         "monthly_dir": "Journal/Monthly", "months": 6,
         "dir": "Journal/Daily", "glob": "*.md", "last": 14},
        {"title": "Your last diary entries", "dir": "keeper-diary", "glob": "[0-9]*.md",
         "last": 2, "source": "database"},
    ],
}

HEADER = """# Boot package

Injected {stamp}. Everything below has already been read for you — don't
re-read these files at wake. **This is your starting point, not your
boundary:** read anything else you need, whenever the moment calls for it —
other days, threads, people, the owner's data files. The section list comes
from `{manifest}`.

In the journal days below, every line carries its card id in brackets after
the speaker letter: `B [1010b]:` under the heading for 2026-10-04 is card
`2026-10-04.1010b`. The app keeps a record of the cards loaded here, and the
packs that load when the owner names a person or thread skip them, so a pack
holds only what you don't already have.
"""


def _natural_key(path):
    """Sort names the way a person would: '99-x' before '205-y', and dates in
    date order."""
    return pagestore.natural_key(path.name)


def load_manifest():
    """(manifest, where_it_came_from). A missing or broken manifest falls back
    to the default list — with a note saying so, because a silently wrong boot
    is the failure this whole script exists to end."""
    path = store.DATA_DIR / MANIFEST_NAME
    if not path.exists():
        return DEFAULT_MANIFEST, "built-in default (no keeper_boot.json)"
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(manifest.get("sections"), list):
            raise ValueError("no 'sections' list")
        return manifest, str(path)
    except (OSError, ValueError, AttributeError) as e:
        return DEFAULT_MANIFEST, f"built-in default ({path} unreadable: {e})"


def content_root(manifest):
    """Where the manifest's paths start: its own `root` (relative to the data
    dir) if it names one, else the content dir."""
    root = manifest.get("root")
    if root:
        return (store.DATA_DIR / root).resolve()
    return Path(store.CONTENT_DIR)


def section_files(section, root):
    """The files one section asks for, in reading order (oldest first).

    `files` lists them by name; `dir` + `glob` + `last` takes the newest N of
    a folder. Names that don't exist are returned anyway — the caller prints a
    'missing' note for them rather than dropping them without a word."""
    if section.get("files"):
        return [root / name for name in section["files"]]
    folder = root / section.get("dir", "")
    if not folder.is_dir():
        return [folder]
    found = sorted((p for p in folder.glob(section.get("glob", "*.md")) if p.is_file()),
                   key=_natural_key)
    last = section.get("last")
    if isinstance(last, int) and last > 0:
        found = found[-last:]
    return found


def _cut(text, max_chars, path):
    """Cut text at max_chars with a note saying where the rest is."""
    if len(text) > max_chars:
        text = (text[:max_chars]
                + f"\n\n*(cut at {max_chars:,} characters — Read {path} for the rest)*")
    return text.rstrip()


def _heading_block(text, heading):
    """The `## heading` section of a markdown text, heading line included, up
    to the next `## ` heading. None when the file has no such heading."""
    lines, taking, block = text.splitlines(), False, []
    for line in lines:
        if line.startswith("## "):
            if taking:
                break
            taking = line[3:].strip().lower() == heading.strip().lower()
        if taking:
            block.append(line)
    return "\n".join(block) if block else None


def render_file(path, max_chars, heading=None):
    """One file as a headed block, cut at max_chars with a note saying where
    the rest is. With `heading`, only that section of the file."""
    if not path.is_file():
        return f"### {path}\n\n*(missing — nothing at this path)*\n"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        return f"### {path}\n\n*(unreadable: {e})*\n"
    if heading:
        # One section of a longer file: say where the rest is.
        block = _heading_block(text, heading)
        if block is None:
            return f"### {path}\n\n*(no \"{heading}\" section in this file)*\n"
        return (f"### {path} — its \"{heading}\" section; the rest of the file is"
                f" there to read\n\n{_cut(block, max_chars, path)}\n")
    return f"### {path}\n\n{_cut(text, max_chars, path)}\n"


def pages_from_database(section, root, max_chars):
    """A folder section loaded through the database: copy the folder's files
    into `journal_pages`, then read the newest ones back as headed blocks.
    None when the folder has no matching pages, so the caller can fall back to
    the files and say what is missing."""
    folder, glob = section.get("dir", ""), section.get("glob", "*.md")
    pagestore.sync_folder(root, folder, glob)
    pages = pagestore.newest(folder, glob, section.get("last"))
    if not pages:
        return None
    return [f"### {root / page['path']}\n\n"
            f"{_cut(page['body'], max_chars, root / page['path'])}\n" for page in pages]


@contextmanager
def _journal_engine(root):
    """The journal engine (tools/stream/stream.py), pointed at this vault.

    The engine finds the vault from an environment variable. The 3 AM rollover
    runs without one, so for the length of the render it is set to the
    manifest's root, then put back."""
    engine_folder = str(Path(__file__).resolve().parents[1] / "tools" / "stream")
    if engine_folder not in sys.path:
        sys.path.insert(0, engine_folder)
    import stream
    had = os.environ.get("TULKU_STREAM_ROOT")
    known = had or os.environ.get("EXOCORTEX_CONTENT_DIR")
    if not known:
        os.environ["TULKU_STREAM_ROOT"] = str(root)
    try:
        yield stream
    finally:
        if not known:
            os.environ.pop("TULKU_STREAM_ROOT", None)


def _render_card_days(conn, root, days):
    """Render each of `days` (ISO strings) from its cards, the way its day
    file looks plus card ids. Returns [(text, cards)] for the days that have
    any cards, in the order given."""
    rendered = []
    with _journal_engine(root) as stream:
        for day in days:
            rows = conn.execute(
                # reply_to lives in card_links now (an `answers` link).
                "SELECT id, who, said_at, (SELECT to_card FROM card_links l WHERE"
                " l.from_card = cards.id AND l.kind = 'answers' LIMIT 1),"
                " kind, refs, session, body FROM cards"
                " WHERE day = ? AND deleted_at IS NULL", (day,)).fetchall()
            day_cards = [stream.Card(
                id=row[0], who=row[1], ts=row[2], reply_to=row[3],
                kind=row[4] or "line", refs=json.loads(row[5] or "[]"),
                session=row[6], body=row[7] or "") for row in rows]
            text = stream.render_day_text(day, day_cards, with_ids=True)
            if text:
                rendered.append((text, day_cards))
    return rendered


def _card_list(rendered):
    """The cards of rendered days as [{"id", "who", "body"}] — what goes on the
    session's load record."""
    return [{"id": card.id, "who": card.who, "body": card.body}
            for _, day_cards in rendered for card in day_cards]


def card_days(section, root, today):
    """The recent journal days, built from the cards in the database (the
    older `cards: true` rule).

    Returns (blocks, cards): the text blocks to print, and the cards they hold
    as [{"id", "who", "body"}]. Walks back from today one day at a time and
    stops when the next day would pass the budget, but always takes at least
    `min_days`. A day is laid out by the day-file renderer, so the context
    line, the Keeper's questions, system reminders and the to-do, streak and
    edit markers all stay in time order with the owner's lines."""
    import sqlstore

    budget = section.get("budget_chars") or DEFAULT_CARD_BUDGET
    least = section.get("min_days") or DEFAULT_MIN_DAYS
    # The cards table is the journal itself (every card is written there the
    # moment it's said), so it is already up to this minute.
    conn = sqlstore.open_db()
    try:
        days = [row[0] for row in conn.execute(
            "SELECT DISTINCT day FROM cards WHERE deleted_at IS NULL"
            " AND day <= ? ORDER BY day DESC LIMIT ?",
            (today.isoformat(), MOST_DAYS))]
        chosen, used = [], 0
        for text, day_cards in _render_card_days(conn, root, days):
            if len(chosen) >= least and used + len(text) > budget:
                break
            chosen.append((text, day_cards))
            used += len(text)
    finally:
        conn.close()
    chosen.reverse()        # reading order: oldest day first
    return [text.rstrip() + "\n" for text, _ in chosen], _card_list(chosen)


# --- The journal, each stretch of time held once ------------------------------

def _monday(day):
    return day - timedelta(days=day.weekday())


def _month_key(day):
    return f"{day.year:04d}-{day.month:02d}"


def _month_end(key):
    year, month = int(key[:4]), int(key[5:])
    first_of_next = date(year + (month == 12), month % 12 + 1, 1)
    return first_of_next - timedelta(days=1)


def _month_before(key):
    """'YYYY-MM' of the month before `key`."""
    year, month = int(key[:4]), int(key[5:])
    return f"{year - (month == 1):04d}-{(month - 2) % 12 + 1:02d}"


def journal_coverage(today, summarised, earliest, monthly_done, months=6):
    """Decide how each stretch of the journal is held at a wake.

    `summarised` is the set of Mondays whose week has a weekly summary,
    `monthly_done` the set of 'YYYY-MM' months that have a paragraph, and
    `earliest` the first day the journal has anything for. Returns
    {"units": [("days", monday) | ("week", monday)] oldest first, "months":
    ["YYYY-MM", …] oldest first}.

    Weeks and months step down the same way days do (Bradie, 2026-12-30: "Do
    a gap similar to the messages. Up to 2 months of weeklies until the month
    is finished"):

      - Days: this week and last week, always. Last week turns into its
        weekly summary once that summary exists.
      - Weeks: every week of this month and last month, as its weekly
        summary. Last month turns into its paragraph once that paragraph
        exists (written on the 8th), so this is up to two months of weeklies.
        A week whose summary isn't written yet stays as its days, and a month
        whose paragraph isn't written yet stays as its weeks.
      - Months: up to `months` paragraphs behind that. Nothing older loads.

    Weeks run Monday to Sunday, as the weekly summaries do. Every week
    appears once, as one kind, so no day is held twice and none is skipped
    between the oldest week held and today. The one overlap is at the seam:
    the week holding a month's 1st also holds a few days of the month before,
    which that month's paragraph covers too."""
    this_monday = _monday(today)
    # Where the weeks begin: the 1st of this month, moved back one month at a
    # time while the month before has no paragraph yet.
    start_key = _month_key(today)
    while _month_before(start_key) not in monthly_done \
            and _month_end(_month_before(start_key)) >= earliest:
        start_key = _month_before(start_key)
    start = date(int(start_key[:4]), int(start_key[5:]), 1)
    # Walk back a week at a time from last week to the week holding `start`.
    units = [("days", this_monday), ("days", this_monday - timedelta(days=7))]
    monday = this_monday - timedelta(days=14)
    while monday + timedelta(days=6) >= max(start, earliest) and len(units) < MOST_WEEKS:
        units.append(("week" if monday in summarised else "days", monday))
        monday -= timedelta(days=7)
    capped = len(units) >= MOST_WEEKS and monday + timedelta(days=6) >= max(start, earliest)
    units.reverse()
    # The months: the month before `start`, and back from there.
    keys, key = [], _month_before(start_key)
    while len(keys) < months and _month_end(key) >= earliest:
        keys.append(key)
        key = _month_before(key)
    keys.reverse()
    return {"units": units, "months": keys, "capped": capped}


def _pages(root, folder, glob):
    """A folder's pages as {name: (path, body)}: through the database (the
    folder is copied into `journal_pages` first, so a page written a minute
    ago is there), or straight from the files if the database can't be read."""
    try:
        pagestore.sync_folder(root, folder, glob)
        return {page["name"]: (root / page["path"], page["body"])
                for page in pagestore.newest(folder, glob)}
    except Exception:
        pages = {}
        for path in sorted((root / folder).glob(glob)):
            if path.is_file():
                try:
                    pages[path.name] = (path, path.read_text(encoding="utf-8"))
                except OSError:
                    pass
        return pages


def journal_section(section, root, today):
    """The journal, each stretch held once (see journal_coverage). Returns
    (blocks, cards, notes): text blocks in reading order (months, then weeks
    and days oldest first), the cards they hold, and plain notes for the
    package and the log (what was missing, whether it's large)."""
    import sqlstore

    weekly_dir = section.get("weekly_dir", "Journal/Weekly")
    monthly_dir = section.get("monthly_dir", "Journal/Monthly")
    max_chars = section.get("max_chars") or DEFAULT_MAX_CHARS
    warn_chars = section.get("warn_chars") or DEFAULT_WARN_CHARS
    weekly_pages, summarised = _pages(root, weekly_dir, "*.md"), {}
    for name, page in weekly_pages.items():
        match = WEEKLY_NAME.match(name)
        if match:
            try:
                summarised[date.fromisocalendar(int(match[1]), int(match[2]), 1)] = page
            except ValueError:
                continue
    monthly_pages = {name[:7]: page for name, page in _pages(root, monthly_dir, "*.md").items()
                     if MONTHLY_NAME.match(name)}

    conn = sqlstore.open_db()
    try:
        first = conn.execute("SELECT MIN(day) FROM cards WHERE deleted_at IS NULL").fetchone()[0]
        starts = [d for d in [date.fromisoformat(first) if first else None,
                              min(summarised) if summarised else None] if d]
        earliest = min(starts) if starts else today
        plan = journal_coverage(today, set(summarised), earliest, set(monthly_pages),
                                months=section.get("months", 6))

        blocks, cards, notes = [], [], []
        # Months, oldest first; a month with no paragraph yet is skipped, and
        # named, so the Keeper knows that stretch isn't in front of it.
        missing = [key for key in plan["months"] if key not in monthly_pages]
        for key in plan["months"]:
            if key in monthly_pages:
                path, body = monthly_pages[key]
                blocks.append(f"### {path}\n\n{_cut(body, max_chars, path)}\n")
        if missing:
            notes.append("no monthly paragraph yet for " + ", ".join(missing))
        # Weeks and days, oldest first. Each day-week renders every day from
        # its Monday to its Sunday (or today) that has cards.
        for kind, monday in plan["units"]:
            if kind == "week":
                path, body = summarised[monday]
                blocks.append(f"### {path}\n\n{_cut(body, max_chars, path)}\n")
                continue
            days = [(monday + timedelta(days=offset)).isoformat() for offset in range(7)
                    if monday + timedelta(days=offset) <= today]
            rendered = _render_card_days(conn, root, days)
            blocks.extend(text.rstrip() + "\n" for text, _ in rendered)
            cards.extend(_card_list(rendered))
    finally:
        conn.close()

    # Say what is held, so the Keeper can see the shape at a glance.
    weeks = [monday for kind, monday in plan["units"] if kind == "week"]
    day_weeks = [monday for kind, monday in plan["units"] if kind == "days"]
    late = [monday for monday in day_weeks if monday < _monday(today) - timedelta(days=7)]
    shape = []
    if plan["months"]:
        held_months = [key for key in plan["months"] if key in monthly_pages]
        if len(held_months) == 1:
            shape.append(f"the month {held_months[0]} as a paragraph")
        elif held_months:
            shape.append(f"months {held_months[0]} to {held_months[-1]} as a paragraph each")
    if weeks:
        shape.append(f"{len(weeks)} weeks as their weekly summary"
                     f" ({weeks[0].isoformat()} to {(weeks[-1] + timedelta(days=6)).isoformat()})")
    shape.append(f"every day from {(_monday(today) - timedelta(days=7)).isoformat()}"
                 f" to {today.isoformat()} card by card")
    if plan["capped"]:
        notes.append(f"monthly paragraphs are missing far back, so only the newest"
                     f" {MOST_WEEKS} weeks are held; older weeks are not loaded")
    if late:
        notes.append("weekly summary not written yet for the week of "
                     + ", ".join(m.isoformat() for m in late) + ", so it is held as days")
    size = sum(len(block) for block in blocks)
    if size > warn_chars:
        notes.append(f"this section is {size:,} characters, past the {warn_chars:,} the"
                     f" manifest expects; nothing was cut")
    header = "*(Held once each: " + "; ".join(shape) + ".)*\n"
    return [header] + blocks, cards, notes


def build_package(today=None):
    """The whole package, and what it loaded: (text, cards). `cards` is every
    journal card in the text as [{"id", "who", "body"}] — what the caller
    writes to the session's record so nothing is loaded a second time."""
    today = today or date.today()
    manifest, source = load_manifest()
    root = content_root(manifest)
    parts = [HEADER.format(stamp=datetime.now().strftime("%A %Y-%m-%d %H:%M"),
                           manifest=source)]
    loaded = []
    weekday = WEEKDAYS[today.weekday()]
    for section in manifest["sections"]:
        if not isinstance(section, dict):
            continue
        only_on = section.get("weekday")
        if only_on and str(only_on).lower() != weekday:
            continue
        max_chars = section.get("max_chars") or DEFAULT_MAX_CHARS
        parts.append(f"## {section.get('title') or 'Files'}\n")
        # Try the database first for the two kinds of section that use it;
        # any fault there falls through to the plain files, with a note.
        blocks = None
        try:
            if section.get("journal"):
                blocks, cards, notes = journal_section(section, root, today)
                loaded.extend(cards)
                for note in notes:
                    parts.append(f"*(Note: {note}.)*\n")
                    print(f"boot_context: {note}", file=sys.stderr)
            elif section.get("cards"):
                blocks, cards = card_days(section, root, today)
                if blocks:
                    loaded.extend(cards)
                    parts.append(f"*({len(blocks)} days, {len(cards)} cards, from the"
                                 f" database. Each line carries its card id.)*\n")
            elif section.get("source") == "database" and not section.get("files"):
                blocks = pages_from_database(section, root, max_chars)
        except Exception as e:  # never let a data fault cost the wake
            blocks = None
            parts.append(f"*(couldn't load this from the database: {e} — the files"
                         f" are below instead)*\n")
        if not blocks:
            blocks = [render_file(path, max_chars, section.get("heading"))
                      for path in section_files(section, root)]
        parts.extend(blocks)
    # Coming up goes last: it's the part that changes every day.
    try:
        import comingup
        parts.append(comingup.format_block(today))
    except Exception as e:  # never let a data fault cost the wake
        parts.append(f"## Coming up\n\n*(couldn't build this section: {e})*\n")
    return "\n".join(parts), loaded


def build(today=None):
    """The whole package as one string."""
    return build_package(today)[0]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Print the Keeper's boot package.")
    parser.add_argument("--date", help="pretend today is YYYY-MM-DD (for testing)")
    args = parser.parse_args(argv)
    today = datetime.strptime(args.date, "%Y-%m-%d").date() if args.date else None
    try:
        print(build(today))
    except Exception as e:
        # Last line of defence: say what broke, in the prompt, and exit clean
        # so the wake itself still happens.
        print(f"# Boot package\n\n*(the boot script failed: {e} — read your "
              f"boot files by hand this once)*")
    return 0


if __name__ == "__main__":
    # Put this run on the runtime map (runtime_sensor.py), same as the other
    # standalone scripts.
    import runtime_sensor
    runtime_sensor.attach()
    sys.exit(main())

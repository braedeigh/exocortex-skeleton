#!/usr/bin/env python3
"""journal_backfill.py — bring the journal from before the cards into cards.

**What this does, in plain English.** The journal became cards (one row per
thing she said, in exo.db) on the day of the cutover. Before that, each day was
a hand-written markdown page in `Journal/Daily/`: her lines as `B:`, the
Keeper's as `K:`, now and then a clock mark like `*[2:15 PM]*`. Nothing that
reads cards could see those days. This script copies her lines out of them into
cards, without touching the pages:

  1. **stage** reads every old page and every Claude Code chat transcript, and
     writes what it would make into a holding area (`journal_backfill/days/
     <day>.json` in the data folder), one file per day. Nothing goes in the
     database.
     - A line on the page that matches a message she typed in a chat gets that
       message's exact words and exact time. Matching forgives what the Keeper
       did while copying: a message cut into two page lines, a line it
       trimmed or padded, its square-bracket and italic notes, a mended typo,
       a photo and her words about it written as two lines. A message she
       sent while the Keeper was still answering counts (Claude Code writes
       those as queue lines, not `user` lines), timed by when she sent it.
     - A line with no chat behind it keeps the page's words, placed by the
       page's clock marks and its order ("about then"), or by its date alone.
       The Keeper's tags (`#career`) and italic notes come out of it; a line
       that was only the Keeper's note is set aside, listed as dropped.
     - "Journal start", "End session" and the like are buttons in words, not
       cards (her answer: "Drop them").
     - A message she typed in a journaling chat that never made it onto the
       page becomes a card too, at its exact time (her answer, 2026-12-29:
       "Yes, all of them"). A chat counts as journaling when enough of its
       messages are on the pages.
     - The Keeper's `K:` lines stay on the pages (her answer: "Leave them on
       the pages").
  2. **A fresh session checks each day** with `audit` (suspected faults) and
     `show`, fixes what's wrong with `drop` / `body` / `time`, and marks the
     day `ok`.
  3. **load** puts only checked days into the cards table, through the
     journal's own table code. Each card can still be corrected for 24 hours
     after it lands, like any card.

**How a card says what it knows about its time.** Its door: `backfill` (exact,
from the chat), `backfill-page` (about), `backfill-day` (the date only).
`journaldb.clock_of` reads it, so the app and the agents' readers never show a
made-up time. A day holding such a card keeps its hand-written page as the
source: the engine never rewrites or removes it (`stream.page_is_source`).

**Which days.** Pages named `YYYY-MM-DD.md` from before the first day that
already has cards. Other files in the folder (a voice transcript page) are
listed by `stage` and left alone.

    journal_backfill.py stage [--day D ...] [--force] [--projects DIR ...]
    journal_backfill.py list
    journal_backfill.py audit [--day D ...]
    journal_backfill.py show D
    journal_backfill.py drop D N --why "..."
    journal_backfill.py body D N --body-file F
    journal_backfill.py time D N "HH:MM" | --none
    journal_backfill.py ok D --by NAME [--note "..."]
    journal_backfill.py reopen D
    journal_backfill.py load (--day D ... | --checked)

Touches: `tools/stream/stream.py` (ids, page protection), `tools/stream/
journaldb.py` (the insert, `clock_of`), `tools/stream/keeper_capture.py` (what
counts as harness text), `store.py` (folders). Design of record:
docs/journal-database.md, "The days before the cards".

Prompt: "look at my Claude chat history when available and then split them
apart into separate cards but keep the source material … Then have a fresh
session check if they're all correct. Mark them all with whatever time is
available in there, but many or most will just have the date."
"""
import argparse
import difflib
import json
import os
import re
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

SKELETON = Path(__file__).resolve().parents[1]
for folder in (SKELETON, SKELETON / "tools" / "stream"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import store  # noqa: E402
import journaldb  # noqa: E402
import keeper_capture  # noqa: E402
import stream  # noqa: E402

# The three doors a copied card can carry — see "How a card says …" above.
DOOR_EXACT, DOOR_ABOUT, DOOR_NONE = "backfill", "backfill-page", "backfill-day"
DOOR_BY_CLOCK = {"exact": DOOR_EXACT, "about": DOOR_ABOUT, "none": DOOR_NONE}

# A chat counts as journaling when at least this many of its messages, and at
# least this share of them, are lines on the old pages.
JOURNAL_CHAT_MIN_MATCHES = 2
JOURNAL_CHAT_MIN_SHARE = 0.3
# How long after the page's own day a matching message may have been typed
# (a page often runs past midnight).
PAGE_RUNS_PAST_MIDNIGHT = timedelta(hours=8)
# Two copies of one message (a resumed chat repeats its history) closer than
# this are one message.
SAME_MESSAGE_WINDOW = timedelta(minutes=2)
# A message sent while the Keeper was answering that also comes back as an
# ordinary line in the same chat, this close, is one message.
QUEUED_ECHO_WINDOW = timedelta(minutes=30)
# How many characters of two texts must agree for a page line and a message
# to be the same thing.
MATCH_PREFIX = 60

_DAY_FILE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.md$")
_CLOCK_MARK = re.compile(r"^\*\[~?(\d{1,2})(?::(\d{2}))?\s?(AM|PM)\b")
# The Keeper's own italic asides under her line: `*(Reassured: …)*`, `*[noted …]*`.
_KEEPER_ASIDE = ("*(", "*[")
_WIKI_LINK = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")
_UPLOAD = re.compile(r"\[uploaded: ([^\]\n]+)\]")
# A note the Keeper added to her line on the page: in square brackets, or
# an italic aside `*(…)*`.
_BRACKET_NOTE = re.compile(r"\[[^\[\]\n]*\]|\*\([^\n]*?\)\*")
# The Keeper's tags at the end of a line of hers: ` #career #rumination`.
_KEEPER_TAGS = re.compile(r"(?:[ \t]+#[A-Za-z][\w-]*)+[ \t]*$", re.M)
# The Keeper's italic note inside her line, and the ones copying out what
# she showed it (a screenshot, a photo, a text), which are kept.
_ITALIC_ASIDE = re.compile(r"\*\(([^\n]*?)\)\*")
_TRANSCRIBING_ASIDE = re.compile(
    r"\s*(?:[\w-]+\s+){0,2}(?:screenshots?|photo|texted|text from|text to)\b", re.I)
# How long a page line or message must be (compared without spaces) before
# one holding the other counts as the same thing.
CONTAINED_MIN = 20
_COMPACTION = "This session is being continued from a previous conversation"
# A whole message that only starts or ends a Keeper session, compared
# normalized (one case, no punctuation). Every variant found in the chats
# before the cutover is here, typos included ("journal atart").
_KEEPER_COMMAND = re.compile(
    r"(?:my )?(?:end (?:session|journal)|endsession|journal(?: (?:start|atart|end|awakening))?"
    r"|start (?:session )?journal|new day journal|(?:return to )?keeper)(?: ttyl)?")


# --- Where things are --------------------------------------------------------

def pages_dir():
    return store.CONTENT_DIR / "Journal" / "Daily"


def stage_dir():
    return store.DATA_DIR / "journal_backfill" / "days"


def default_project_dirs():
    """Every Claude Code project folder on this machine: a journaling chat
    could have been opened from any of them."""
    root = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude")) / "projects"
    return sorted(path for path in root.glob("*") if path.is_dir())


def first_card_day(conn):
    """The first day that has cards of its own (not copied from an old page):
    the old days are the ones before."""
    row = conn.execute("SELECT MIN(day) FROM cards WHERE door IS NULL OR door NOT LIKE ?",
                       (stream.BACKFILL_DOOR + "%",)).fetchone()
    return row[0] if row and row[0] else "9999-12-31"


# --- Reading the old pages ---------------------------------------------------

def plain(text):
    """A page line in her own words: `[[Adam]]` → `Adam`, `[[x|y]]` → `y`.
    The Keeper added the brackets when it wrote the page."""
    return _WIKI_LINK.sub(lambda m: m.group(2) or m.group(1), text or "")


def page_entries(path, day):
    """Her lines on one page, in page order, as dicts {line, text, mark}:
    `line` is the page line it starts on, `mark` the clock mark above it
    (a datetime) or None. A `B:` line runs on until the next `B:`, `K:`,
    clock mark, rule, heading or Keeper's italic aside."""
    entries, current, mark = [], None, None
    for number, raw in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        stripped = raw.strip()
        clock = _CLOCK_MARK.match(stripped)
        ends = (raw.startswith(("B:", "K:")) or clock or stripped == "---"
                or raw.startswith("#") or stripped.startswith(_KEEPER_ASIDE))
        if ends and current is not None:
            entries.append(current)
            current = None
        if clock:
            hour = int(clock.group(1)) % 12 + (12 if clock.group(3) == "PM" else 0)
            mark = datetime.strptime(day, "%Y-%m-%d") + timedelta(
                hours=hour, minutes=int(clock.group(2) or 0))
        elif raw.startswith("B:"):
            current = {"line": number, "text": raw[2:].strip(), "mark": mark}
        elif current is not None and not ends:
            current["text"] += "\n" + raw
    if current is not None:
        entries.append(current)
    for entry in entries:
        entry["text"] = plain(entry["text"]).strip()
    # A Keeper command the Keeper wrote down as her line is no card either.
    return [entry for entry in entries if entry["text"] and not is_keeper_command(entry["text"])]


def old_pages(before_day):
    """{day: path} for every `YYYY-MM-DD.md` page before `before_day`, and
    the other files in the folder, which are left alone."""
    pages, others = {}, []
    for path in sorted(pages_dir().glob("*.md")):
        found = _DAY_FILE.match(path.name)
        if found and found.group(1) < before_day:
            pages[found.group(1)] = path
        elif not found and path.name[:10] < before_day:
            others.append(path.name)
    return pages, others


# --- Reading the chats -------------------------------------------------------

def normalized(text):
    """Text for comparing: no upload markers or links, no punctuation, one case."""
    text = _UPLOAD.sub(" ", plain(text))
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def _local(stamp):
    """A transcript's UTC stamp as local time without a zone (how cards keep time)."""
    try:
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone().replace(tzinfo=None, microsecond=0)


def _message_text(record):
    """Her typed text from one ordinary transcript line, or None when it
    isn't her typing: a tool result, the harness's own text, a slash command,
    a summary the harness writes when a chat runs long, a Keeper command."""
    if (record.get("type") != "user" or record.get("isSidechain") or record.get("isMeta")
            or record.get("isCompactSummary")):
        return None
    content = (record.get("message") or {}).get("content")
    if isinstance(content, list):
        if any(isinstance(block, dict) and block.get("type") == "tool_result" for block in content):
            return None
        content = "\n".join(block.get("text", "") for block in content
                            if isinstance(block, dict) and block.get("type") == "text")
    return _her_words(content)


def _queued_text(record):
    """Her text from a message she sent while the Keeper was still answering,
    or None. Claude Code doesn't write such a message as a `user` line: it
    writes a `queued_command` attachment when the message is delivered (and
    a `queue-operation` enqueue line when she pressed enter, read apart)."""
    attachment = record.get("attachment") or {}
    if (record.get("type") != "attachment" or record.get("isSidechain")
            or attachment.get("type") != "queued_command" or attachment.get("commandMode") != "prompt"):
        return None
    return _her_words(attachment.get("prompt"))


def _her_words(content):
    """The same filters for every way a message arrives: harness text, slash
    commands, interrupt notes, long-chat summaries and Keeper commands are
    not her talking."""
    if not isinstance(content, str):
        return None
    text = content.strip()
    if (not text or text.startswith(keeper_capture.SYNTHETIC_PREFIXES) or text.startswith("/")
            or text.startswith("[Request interrupted") or text.startswith(_COMPACTION)
            or text.startswith("Caveat:") or is_keeper_command(text)):
        return None
    return text


def is_keeper_command(text):
    """True when a message only tells the Keeper to start or end a session
    ("Journal start", "end session ttyl"): a button press in words, like a
    slash command, so not a card. A sentence that merely mentions ending a
    session is kept — the whole message has to be the command.
    Owner's answer on these, 2026-12-30: "Drop them"."""
    return bool(_KEEPER_COMMAND.fullmatch(normalized(text)))


def read_messages(project_dirs, before):
    """Every message she typed before `before` (a datetime), oldest first,
    as dicts {at, text, session}. A file is read only up to its first line
    past `before` (a transcript only ever grows forward), and two copies of
    one message are kept once.

    A message she sent while the Keeper was answering is timed by its
    enqueue line (when she pressed enter), else by its delivery. A few such
    messages also come back as an ordinary line; within QUEUED_ECHO_WINDOW in
    the same chat that is one message."""
    found = []
    for folder in project_dirs:
        for path in folder.glob("*.jsonl"):
            try:
                handle = path.open(encoding="utf-8", errors="replace")
            except OSError:
                continue
            enqueued = {}       # her queued text -> the times she pressed enter on it
            with handle:
                for line in handle:
                    if '"timestamp"' not in line:
                        continue
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    at = _local(record.get("timestamp"))
                    if at is None:
                        continue
                    if at >= before:
                        break
                    if record.get("type") == "queue-operation":
                        if record.get("operation") == "enqueue" and isinstance(record.get("content"), str):
                            enqueued.setdefault(record["content"].strip(), []).append(at)
                        continue
                    queued = False
                    text = _message_text(record)
                    if text is None:
                        text = _queued_text(record)
                        if text is None:
                            continue
                        queued = True
                        pressed = [moment for moment in enqueued.get(text, []) if moment <= at]
                        if pressed:
                            enqueued[text].remove(pressed[-1])
                            at = pressed[-1]
                    if keeper_capture._off_record_suppressed(text):
                        continue
                    # A long paste shows only as its file's marker: put the words back
                    # first, so the page line holding those words can pair with it.
                    found.append({"at": at, "text": resolve_pastes(text), "session": path.stem,
                                  "queued": queued})
    found.sort(key=lambda message: (message["at"], message["session"]))
    kept, last_seen = [], {}
    for message in found:
        key = normalized(message["text"])
        previous = last_seen.get(key)
        if previous is not None and (
                message["at"] - previous["at"] <= SAME_MESSAGE_WINDOW
                or ((message["queued"] or previous["queued"]) and message["session"] == previous["session"]
                    and message["at"] - previous["at"] <= QUEUED_ECHO_WINDOW)):
            continue
        last_seen[key] = message
        kept.append(message)
    return kept


def resolve_pastes(text):
    """A long paste shows in the chat only as `[uploaded: …_paste.txt]`; put
    the pasted words back when the file is still kept. Photos keep their marker."""
    def swap(match):
        name = match.group(1).rsplit("/", 1)[-1]
        if not name.endswith("_paste.txt"):
            return match.group(0)
        for folder in (store.UPLOAD_DIR, store.UPLOAD_ARCHIVE_DIR):
            candidate = folder / name
            if candidate.is_file():
                try:
                    return candidate.read_text(encoding="utf-8", errors="replace").strip()
                except OSError:
                    break
        return match.group(0)
    return _UPLOAD.sub(swap, text)


# --- Matching page lines to messages -----------------------------------------

def same_words(page_key, message_key):
    """True when a page line and a message say the same thing: equal, or one
    begins with the other's first MATCH_PREFIX characters. Both are compared
    without spaces (`_squashed`, `_page_key`), so a typo the Keeper mended
    while copying ("Ihope" → "I hope") doesn't keep them apart."""
    if not page_key or not message_key:
        return False
    head = min(MATCH_PREFIX, len(page_key), len(message_key))
    if head < 12:
        return page_key == message_key
    return page_key[:head] == message_key[:head]


def match_page(day, entries, messages, taken):
    """Pair each page line with the message it came from, walking the page in
    order and taking each message once. Sets entry['message']."""
    start = datetime.strptime(day, "%Y-%m-%d")
    window = [index for index, message in enumerate(messages)
              if start <= message["at"] < start + timedelta(days=1) + PAGE_RUNS_PAST_MIDNIGHT]
    for entry in entries:
        entry["message"] = None
    for position, entry in enumerate(entries):
        if entry.get("covered"):
            continue
        key = _page_key(entry["text"])
        for index in window:
            if index in taken:
                continue
            # A photo message pairs with the page line naming the same file.
            names = [name.rsplit("/", 1)[-1] for name in _UPLOAD.findall(messages[index]["text"])]
            by_photo = any(name in entry["text"] for name in names)
            if same_words(key, _squashed(messages[index]["text"])) or by_photo:
                taken.add(index)
                entry["message"] = index
                if by_photo:
                    _cover_photo_words(entries, position, messages[index]["text"])
                break
    match_split_lines(entries, messages, window, taken)
    match_trimmed_lines(entries, messages, window, taken)


def _squashed(text):
    """Text for comparing a message with the page lines it was cut into: the
    comparing form with the spaces taken out too, since the cut can fall
    mid-word ("terrifiedMy long covid…" became "terrified" / "My long covid…")."""
    return normalized(text).replace(" ", "")


def _page_key(text):
    """A page line for comparing with her messages: squashed like them, and
    without the Keeper's square-bracket notes ("[re the peptides] Well …",
    "… [6 hours until the meeting.]"), which she never typed."""
    return _squashed(_BRACKET_NOTE.sub(" ", text))


def page_body(text):
    """A page line's words as a card, for a line no chat holds: without the
    Keeper's tags at the ends of lines (`#career #rumination`, March and
    April) and without its italic notes `*(…)*` — except a note copying out
    a screenshot or a text she showed, the same reading a photo card keeps.
    Empty when nothing on the line is hers.
    Owner's rule on tags (2026-11-16): "i don't want [tags] in the cards themselves"."""
    def aside(match):
        return match.group(0) if _TRANSCRIBING_ASIDE.match(match.group(1)) else " "
    cleaned = _ITALIC_ASIDE.sub(aside, _KEEPER_TAGS.sub("", text))
    if cleaned == text:
        return text.strip()
    lines = [" ".join(line.split()) for line in cleaned.splitlines()]
    cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(lines).strip())
    # What's left once the Keeper's notes are out: if only punctuation, the
    # line held nothing of hers.
    return cleaned if re.search(r"\w", cleaned) else ""


def _cover_photo_words(entries, position, message_text):
    """A photo message with words of hers: the Keeper often wrote the photo
    as one page line and her words as the next. That next line is part of
    the same message, so it joins the photo line's card instead of becoming
    a second, guessed one."""
    if position + 1 >= len(entries):
        return
    following = entries[position + 1]
    words = _page_key(following["text"])
    if (following["message"] is None and not following.get("covered")
            and len(words) >= 8 and words in _squashed(message_text)):
        entry = entries[position]
        entry["covers"] = [entry["line"], following["line"]]
        entry["text"] = entry["text"] + "\n\n" + following["text"]
        following["covered"] = True


def match_trimmed_lines(entries, messages, window, taken):
    """Pair a page line the Keeper trimmed or padded with its message: one
    holds the other whole ("Check time pls. I feel bad …" on the page as
    "I feel bad …"; "2:00 pm. Ate lunch …" as "Ate lunch …"), both at
    least CONTAINED_MIN characters. Runs last, after exact and split pairs."""
    for entry in entries:
        if entry["message"] is not None or entry.get("covered"):
            continue
        key = _page_key(entry["text"])
        if len(key) < CONTAINED_MIN:
            continue
        for index in window:
            if index in taken:
                continue
            whole = _squashed(messages[index]["text"])
            if len(whole) >= CONTAINED_MIN and (key in whole or whole in key):
                taken.add(index)
                entry["message"] = index
                break


def match_split_lines(entries, messages, window, taken):
    """Pair a message the Keeper wrote as two or more page lines with the run
    of them: consecutive page lines still unpaired whose words, run together,
    are the message's (equal, or agreeing on the first MATCH_PREFIX
    characters). The first line of the run takes the message and lists the
    run in entry['covers']; the others are marked entry['covered']."""
    for start, entry in enumerate(entries):
        if entry["message"] is not None or entry.get("covered"):
            continue
        for index in window:
            if index in taken:
                continue
            whole = _squashed(messages[index]["text"])
            combined, run = _page_key(entry["text"]), [start]
            if len(whole) < 12 or not combined or not whole.startswith(combined):
                continue
            # Grow the run while the next unpaired line carries on the message.
            while run[-1] + 1 < len(entries) and len(combined) < len(whole):
                following = entries[run[-1] + 1]
                piece = _page_key(following["text"])
                if following["message"] is not None or following.get("covered") or not piece:
                    break
                grown = combined + piece
                if not (whole.startswith(grown) or grown.startswith(whole)):
                    break
                combined, run = grown, run + [run[-1] + 1]
            if len(run) < 2:
                continue
            if combined.startswith(whole) or len(combined) >= MATCH_PREFIX:
                taken.add(index)
                entry["message"] = index
                entry["covers"] = [entries[number]["line"] for number in run]
                entry["text"] = "\n".join(entries[number]["text"] for number in run)
                for number in run[1:]:
                    entries[number]["covered"] = True
                break


def journaling_sessions(messages, taken):
    """The chats where she was journaling: enough of their messages are on
    the pages (JOURNAL_CHAT_MIN_MATCHES, JOURNAL_CHAT_MIN_SHARE)."""
    totals, matched = {}, {}
    for index, message in enumerate(messages):
        totals[message["session"]] = totals.get(message["session"], 0) + 1
        if index in taken:
            matched[message["session"]] = matched.get(message["session"], 0) + 1
    return {session for session, total in totals.items()
            if matched.get(session, 0) >= max(JOURNAL_CHAT_MIN_MATCHES,
                                              JOURNAL_CHAT_MIN_SHARE * total)}


def choose_body(message_text, page_text):
    """Her exact typed words, unless the message was a photo and the page
    holds more: then the Keeper wrote what the photo said onto the page, and
    that writing is kept (with the photo's marker). Returns (body, flags)."""
    typed = resolve_pastes(message_text)
    typed_key, page_key = normalized(typed), normalized(page_text)
    # Only a photo message: anywhere else the page's extra words are the
    # Keeper's notes in brackets or italics, and her typed words win.
    has_photo = any(not name.endswith("_paste.txt") for name in _UPLOAD.findall(message_text))
    if (has_photo and len(page_key) > len(typed_key) + 30
            and (not typed_key or typed_key[:40] in page_key)):
        markers = " ".join(f"[uploaded: {name}]" for name in _UPLOAD.findall(message_text))
        body = (markers + "\n\n" + page_text).strip() if markers and markers not in page_text else page_text
        return body, ["page-text"]
    return typed, []


# --- Building one day's cards ------------------------------------------------

def _stamp(moment):
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def build_day(day, entries, messages, journal_sessions, extra_indexes):
    """The cards one page (or one page-less day of chat) would make, in time
    order, each {said_at, clock, session, body, source, page_line, flags},
    and the page lines set aside because none of their words were hers."""
    cards, set_aside, last_known, order = [], [], None, 0
    for entry in entries:
        if entry.get("covered"):
            continue        # one line of a message the Keeper split; its first line holds the card
        index = entry.get("message")
        if index is not None:
            message = messages[index]
            body, flags = choose_body(message["text"], entry["text"])
            moment, clock, session, source = message["at"], "exact", message["session"], "page+chat"
        else:
            body, flags, session, source = page_body(entry["text"]), [], None, "page"
            if not body:
                # Nothing of hers on the line: the Keeper's own description.
                set_aside.append({"said_at": None, "clock": None, "session": None,
                                  "body": entry["text"], "source": "page", "page_line": entry["line"],
                                  "page_lines": [entry["line"]], "flags": [],
                                  "why": "the Keeper's description, not her words; it stays on the page"})
                continue
            if body != entry["text"]:
                flags = ["keeper-notes-removed"]
            candidates = [moment for moment in (entry["mark"],
                          last_known + timedelta(seconds=1) if last_known else None) if moment]
            if candidates:
                moment, clock = max(candidates), "about"
            else:
                # Only the date: the clock part is an order counter, never shown.
                moment = datetime.strptime(day, "%Y-%m-%d") + timedelta(seconds=order)
                clock = "none"
                order += 1
        if clock != "none":
            last_known = moment
        cards.append({"said_at": _stamp(moment), "clock": clock, "session": session,
                      "body": body, "source": source, "page_line": entry["line"],
                      "page_lines": entry.get("covers") or [entry["line"]],
                      "flags": flags + (["split-on-page"] if entry.get("covers") else [])})
    for index in extra_indexes:
        message = messages[index]
        cards.append({"said_at": _stamp(message["at"]), "clock": "exact",
                      "session": message["session"], "body": resolve_pastes(message["text"]),
                      "source": "chat", "page_line": None, "page_lines": [],
                      "flags": ["not-on-page"]})
    cards.sort(key=lambda card: card["said_at"])
    for number, card in enumerate(cards, 1):
        card["n"] = number
    return cards, set_aside


def _read_stage(day):
    path = stage_dir() / f"{day}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _write_stage(day, staged):
    stage_dir().mkdir(parents=True, exist_ok=True)
    path = stage_dir() / f"{day}.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(staged, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    temporary.replace(path)


def stage(days=None, force=False, project_dirs=None, out=sys.stdout):
    """Build the holding area. A day already checked is rebuilt only with
    `force`; a loaded day never."""
    with closing(journaldb.connect(stream.db_path())) as conn:
        cutoff = first_card_day(conn)
    pages, others = old_pages(cutoff)
    messages = read_messages(project_dirs or default_project_dirs(),
                             datetime.strptime(cutoff, "%Y-%m-%d"))
    taken, entries_by_day = set(), {}
    for day, path in sorted(pages.items()):
        entries_by_day[day] = page_entries(path, day)
        match_page(day, entries_by_day[day], messages, taken)
    journal = journaling_sessions(messages, taken)
    # Messages from journaling chats that no page kept, by the day they were said.
    extra = {}
    for index, message in enumerate(messages):
        if index not in taken and message["session"] in journal:
            extra.setdefault(message["at"].strftime("%Y-%m-%d"), []).append(index)
    wanted = set(days) if days else set(pages) | set(extra)
    written = 0
    for day in sorted(wanted):
        existing = _read_stage(day)
        if existing and existing.get("status") == "loaded":
            print(f"{day}: already loaded — left alone", file=out)
            continue
        if existing and existing.get("status") == "checked" and not force:
            print(f"{day}: checked — left alone (use --force to rebuild)", file=out)
            continue
        cards, set_aside = build_day(day, entries_by_day.get(day, []), messages, journal,
                                     extra.get(day, []))
        if not cards:
            continue
        # A card whose time falls on or after the first carded day would land
        # among the real cards: it is held back for the checker to place.
        held = [card for card in cards if card["said_at"][:10] >= cutoff]
        cards = [card for card in cards if card["said_at"][:10] < cutoff]
        _write_stage(day, {
            "day": day, "page": f"Journal/Daily/{day}.md" if day in pages else None,
            "status": "staged", "staged_at": journaldb.now_text(),
            "cards": cards, "held": held, "dropped": set_aside, "checked": None, "loaded": None})
        written += 1
    print(f"staged {written} day(s); {len(messages)} chat messages before {cutoff},"
          f" {len(taken)} matched to page lines, {len(journal)} journaling chats", file=out)
    if others:
        print("left alone (not a day page): " + ", ".join(others), file=out)
    return written


# --- Checking ----------------------------------------------------------------

def _all_staged():
    return [json.loads(path.read_text(encoding="utf-8"))
            for path in sorted(stage_dir().glob("*.json"))] if stage_dir().exists() else []


def list_days(out=sys.stdout):
    totals, overall = {}, {"exact": 0, "about": 0, "none": 0, "not-on-page": 0, "page-text": 0,
                           "split-on-page": 0}
    for staged in _all_staged():
        clocks = {"exact": 0, "about": 0, "none": 0}
        for card in staged["cards"]:
            clocks[card["clock"]] += 1
            overall[card["clock"]] += 1
            for flag in card["flags"]:
                if flag in overall:
                    overall[flag] += 1
        flagged = sum(1 for card in staged["cards"] if card["flags"])
        totals[staged["status"]] = totals.get(staged["status"], 0) + 1
        print(f"{staged['day']}  {staged['status']:<8} {len(staged['cards']):>3} cards"
              f"  exact {clocks['exact']:>3}  about {clocks['about']:>3}  date-only {clocks['none']:>3}"
              f"  flagged {flagged:>3}  held {len(staged['held'])}"
              + ("" if staged["page"] else "  (no page)"), file=out)
    print(", ".join(f"{count} {status}" for status, count in sorted(totals.items())) or "nothing staged",
          file=out)
    print(f"{sum(overall[clock] for clock in ('exact', 'about', 'none'))} cards: exact {overall['exact']},"
          f" about {overall['about']}, date-only {overall['none']}; not-on-page {overall['not-on-page']},"
          f" page-text {overall['page-text']}, split-on-page {overall['split-on-page']}", file=out)


def show(day, out=sys.stdout):
    """The page's own lines, then the cards it would make, for a checker to compare."""
    staged = _need(day)
    if staged["page"]:
        print(f"=== page {staged['page']} — her lines", file=out)
        for entry in page_entries(store.CONTENT_DIR / staged["page"], day):
            print(f"[line {entry['line']}] {entry['text']}", file=out)
    print(f"\n=== {len(staged['cards'])} cards ({staged['status']})", file=out)
    for card in staged["cards"]:
        when = {"exact": card["said_at"][11:16], "about": "~" + card["said_at"][11:16],
                "none": "date only"}[card["clock"]]
        lines = card.get("page_lines") or ([card["page_line"]] if card["page_line"] else [])
        where = ("page line" + ("s " if len(lines) > 1 else " ") + ", ".join(map(str, lines))
                 if lines else "chat only")
        flags = f"  [{', '.join(card['flags'])}]" if card["flags"] else ""
        print(f"\n#{card['n']}  {when}  {card['source']} ({where}){flags}\n{card['body']}", file=out)
    for card in staged["held"]:
        print(f"\nHELD (falls on or after the first carded day, not loaded): {card['said_at']}"
              f"\n{card['body']}", file=out)
    for card in staged["dropped"]:
        print(f"\nDROPPED ({card.get('why')}): {card['body'][:200]}", file=out)


# --- Audit: suspected faults, for the checker -------------------------------

_STRAY_START = re.compile(r"^[\\|~^`]")
_LOOKS_PASTED = ("Traceback (most recent call last)", "$ ", "```")


def audit_day(staged):
    """The suspected faults on one staged day, as (card number or None, what).
    Nothing here is certain: each is a thing for the checker to look at."""
    day, cards, found = staged["day"], staged["cards"], []
    page_cards = [card for card in cards if card["source"] != "chat"]
    for card in cards:
        body, key = card["body"], _squashed(card["body"])
        # A chat card that repeats a page card: the same words twice.
        if card["source"] == "chat":
            for other in page_cards:
                other_key = _squashed(other["body"])
                shorter = min(len(key), len(other_key))
                if shorter >= 8 and (key in other_key or other_key in key):
                    found.append((card["n"], f"duplicate of #{other['n']}"))
                    break
        # A chat card nearly the same as a page card: the Keeper mended a typo
        # while copying ("tofay" → "today"), so the two never paired.
        if card["source"] == "chat" and len(key) >= 12:
            for other in page_cards:
                other_key = _squashed(other["body"])
                if (other["source"] == "page" and abs(len(other_key) - len(key)) <= 4
                        and difflib.SequenceMatcher(None, key, other_key).ratio() >= 0.9
                        and key != other_key):
                    found.append((card["n"], f"nearly the same as #{other['n']}"))
                    break
        # A very short fragment: often a line the Keeper cut off a longer one.
        if len(normalized(body)) <= 3 and "[uploaded:" not in body:
            found.append((card["n"], f"very short: {body!r}"))
        # A stray character at the start, a slip of the keyboard.
        if _STRAY_START.match(body):
            found.append((card["n"], f"stray character at the start: {body[:20]!r}"))
        # Text that isn't her talking: commands, harness text, pasted logs.
        if (body.startswith("/") or body.startswith(keeper_capture.SYNTHETIC_PREFIXES)
                or is_keeper_command(body) or body.lstrip().startswith("<")):
            found.append((card["n"], f"looks like a command: {body[:40]!r}"))
        elif any(mark in body for mark in _LOOKS_PASTED) or len(body) > 3000:
            found.append((card["n"], f"looks pasted ({len(body)} characters)"))
        # A card whose time is off its page's day (past the page's small hours).
        next_morning = (datetime.strptime(day, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        if not (card["said_at"][:10] == day
                or (card["said_at"][:10] == next_morning and card["source"] != "chat")):
            found.append((card["n"], f"on the wrong day: {card['said_at']}"))
    # The same words twice on one day.
    seen = {}
    for card in cards:
        key = _squashed(card["body"])
        if key and key in seen:
            found.append((card["n"], f"same words as #{seen[key]}"))
        seen.setdefault(key, card["n"])
    # A line of hers on the page that became no card (and wasn't dropped).
    if staged["page"]:
        covered = {line for card in cards + staged["dropped"]
                   for line in (card.get("page_lines") or [card.get("page_line")]) if line}
        for entry in page_entries(store.CONTENT_DIR / staged["page"], day):
            if entry["line"] not in covered:
                found.append((None, f"page line {entry['line']} made no card: {entry['text'][:60]!r}"))
    return found


def audit(days=None, out=sys.stdout):
    """Print every staged day's suspected faults; returns how many."""
    total = 0
    for staged in _all_staged():
        if days and staged["day"] not in days:
            continue
        found = audit_day(staged)
        for number, what in found:
            print(f"{staged['day']}  {'#' + str(number) if number else '  -'}  {what}", file=out)
        total += len(found)
    print(f"{total} suspected fault(s)", file=out)
    return total


def _need(day):
    staged = _read_stage(day)
    if staged is None:
        raise SystemExit(f"{day}: nothing staged")
    return staged


def _need_open(day):
    staged = _need(day)
    if staged["status"] == "loaded":
        raise SystemExit(f"{day}: already loaded — correct a loaded card through the journal")
    return staged


def _card(staged, number):
    for card in staged["cards"]:
        if card["n"] == number:
            return card
    raise SystemExit(f"{staged['day']}: no card #{number}")


def drop(day, number, why):
    staged = _need_open(day)
    card = _card(staged, number)
    staged["cards"].remove(card)
    staged["dropped"].append(dict(card, why=why))
    staged["status"] = "staged"
    _write_stage(day, staged)


def set_body(day, number, body):
    staged = _need_open(day)
    card = _card(staged, number)
    card["body"] = body.strip()
    card["flags"] = sorted(set(card["flags"]) | {"body-by-checker"})
    staged["status"] = "staged"
    _write_stage(day, staged)


def set_time(day, number, clock_text=None):
    """Give a card a time the checker found ("HH:MM", about), or take it back
    to the date only (None)."""
    staged = _need_open(day)
    card = _card(staged, number)
    if clock_text is None:
        card["clock"] = "none"
        card["said_at"] = f"{day} 00:00:{min(number, 59):02d}"
    else:
        hour, minute = (int(part) for part in clock_text.split(":"))
        card["clock"] = "about"
        card["said_at"] = f"{day} {hour:02d}:{minute:02d}:00"
    card["flags"] = sorted(set(card["flags"]) | {"time-by-checker"})
    staged["cards"].sort(key=lambda item: item["said_at"])
    staged["status"] = "staged"
    _write_stage(day, staged)


def mark_ok(day, by, note=None):
    staged = _need_open(day)
    staged["status"] = "checked"
    staged["checked"] = {"by": by, "at": journaldb.now_text(), "note": note}
    _write_stage(day, staged)


def reopen(day):
    staged = _need_open(day)
    staged["status"] = "staged"
    staged["checked"] = None
    _write_stage(day, staged)


# --- Loading -----------------------------------------------------------------

def load(days=None, checked=False, out=sys.stdout):
    """Put checked days into the cards table, one transaction per day. A day
    not checked is refused; a day already loaded is skipped."""
    chosen = [staged for staged in _all_staged()
              if (days and staged["day"] in days) or (checked and staged["status"] == "checked")]
    loaded = 0
    with closing(journaldb.connect(stream.db_path())) as conn:
        cutoff = first_card_day(conn)
        for staged in chosen:
            day = staged["day"]
            if staged["status"] == "loaded":
                print(f"{day}: already loaded", file=out)
                continue
            if staged["status"] != "checked":
                print(f"{day}: not checked yet — refused", file=out)
                continue
            saved_at = journaldb.now_text()
            ids = []
            conn.execute("BEGIN IMMEDIATE")
            try:
                for card in staged["cards"]:
                    if card["said_at"][:10] >= cutoff:
                        raise SystemExit(f"{day}: card #{card['n']} falls on a carded day")
                    moment = datetime.strptime(card["said_at"], "%Y-%m-%d %H:%M:%S")
                    card_id = stream.mint_id(moment, "B", conn)
                    journaldb.insert_card(conn, id=card_id, who="B", said_at=card["said_at"],
                                          body=card["body"], door=DOOR_BY_CLOCK[card["clock"]],
                                          session=card["session"], saved_at=saved_at)
                    card["id"] = card_id
                    ids.append(card_id)
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            staged["status"] = "loaded"
            staged["loaded"] = {"at": saved_at, "ids": ids}
            _write_stage(day, staged)
            loaded += 1
            print(f"{day}: loaded {len(ids)} cards", file=out)
    months = {staged["day"][:7] for staged in chosen if staged["status"] == "loaded"}
    for month in sorted(months):
        try:
            stream.render_month_index(month)
        except Exception:
            pass        # the month index is a derived view; `render --all` redraws it
    return loaded


def main(argv=None):
    parser = argparse.ArgumentParser(description="Bring the pre-card journal into cards.")
    verbs = parser.add_subparsers(dest="verb", required=True)
    verb = verbs.add_parser("stage")
    verb.add_argument("--day", action="append")
    verb.add_argument("--force", action="store_true")
    verb.add_argument("--projects", action="append", type=Path)
    verbs.add_parser("list")
    verb = verbs.add_parser("audit")
    verb.add_argument("--day", action="append")
    verb = verbs.add_parser("show")
    verb.add_argument("day")
    verb = verbs.add_parser("drop")
    verb.add_argument("day")
    verb.add_argument("n", type=int)
    verb.add_argument("--why", required=True)
    verb = verbs.add_parser("body")
    verb.add_argument("day")
    verb.add_argument("n", type=int)
    verb.add_argument("--body-file", required=True, type=Path)
    verb = verbs.add_parser("time")
    verb.add_argument("day")
    verb.add_argument("n", type=int)
    verb.add_argument("clock", nargs="?")
    verb.add_argument("--none", action="store_true")
    verb = verbs.add_parser("ok")
    verb.add_argument("day")
    verb.add_argument("--by", required=True)
    verb.add_argument("--note")
    verb = verbs.add_parser("reopen")
    verb.add_argument("day")
    verb = verbs.add_parser("load")
    verb.add_argument("--day", action="append")
    verb.add_argument("--checked", action="store_true")
    args = parser.parse_args(argv)

    if args.verb == "stage":
        stage(args.day, args.force, args.projects)
    elif args.verb == "list":
        list_days()
    elif args.verb == "audit":
        audit(args.day)
    elif args.verb == "show":
        show(args.day)
    elif args.verb == "drop":
        drop(args.day, args.n, args.why)
    elif args.verb == "body":
        set_body(args.day, args.n, args.body_file.read_text(encoding="utf-8"))
    elif args.verb == "time":
        if not args.none and not args.clock:
            parser.error("time needs HH:MM or --none")
        set_time(args.day, args.n, None if args.none else args.clock)
    elif args.verb == "ok":
        mark_ok(args.day, args.by, args.note)
    elif args.verb == "reopen":
        reopen(args.day)
    elif args.verb == "load":
        if not args.day and not args.checked:
            parser.error("load needs --day or --checked")
        load(args.day, args.checked)
    return 0


if __name__ == "__main__":
    # Put this run on the runtime map (runtime_sensor.py), same as the other
    # standalone scripts.
    import runtime_sensor
    runtime_sensor.attach()
    sys.exit(main())

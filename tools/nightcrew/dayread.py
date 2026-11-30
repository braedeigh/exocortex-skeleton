#!/usr/bin/env python3
"""dayread.py — what the night crew reads from her day, and what it may do with it.

Plain English: the night crew used to take its work from her dev notes. In its
"day" mode it takes it from her day instead: the journal cards SHE wrote
yesterday (her complaints, wishes, "this is annoying") and a short summary of
which pages she actually spent time on. One planner agent reads those and
proposes at most two small app changes, each quoting the card it came from.
This file is everything around that agent that must NOT be the agent:

  - the allowance gate: skip the night when her Claude subscription window is
    already mostly used (`allowance_says_skip`);
  - the inputs, extracted by trusted code, so the agent never queries the
    database itself (`her_cards`, `usage_summary`);
  - the planner's brief (`PLANNER_BRIEF`);
  - the check on what it wrote back (`validate_requests`): too many requests,
    or a request citing a card it was never shown, is dropped and logged —
    the agent proposes, this file owns the record (the same inbox pattern
    scripts/spark_morning.py uses);
  - turning a valid request into a queue row the night loop already knows how
    to work (`as_queue_row`), with her real words quoted from the card itself,
    never from the agent's retelling.

Turns she sent off the record never reach here: the capture hook
(tools/stream/keeper_capture.py) refuses to mint a card for them, so they are
not in `cards` at all.

Touches: exo.db through sqlstore.open_db (tables `cards`, `attention_segments`,
`sessions`, `session_turns`, `ui_events`), journalcards.py (reading live cards),
scripts/usage_ledger.py (the subscription gauge), scripts/nightcrew_run.py (the
caller), tests/test_nightcrew_dayread.py.

Prompt: "an auto bot in my exocortex that builds things based on my feedback
that I just let run hog wild ... It would update me daily about what changed"
— with the plan cut to: read yesterday's journal and usage, propose at most two
small app changes, each quoting her words.
"""
import hashlib
import json
from datetime import date, datetime, timedelta

# --- the allowance gate -------------------------------------------------------

# Skip the night when her subscription window is this full. The crew shares
# the window with everything she does by day, and a night that spends the last
# fifth of it leaves her throttled at breakfast. Both gauges count (the
# 5-hour session window and the weekly one), and the fuller one decides.
ALLOWANCE_STOP_PERCENT = 80


def allowance_says_skip(snapshot):
    """(skip, why) for one reading of the subscription gauge.

    An empty or unreadable reading runs anyway: the night's own throttle stop
    (nightcrew_run.looks_throttled) is still the net under it, and a gauge
    that fails to read must not silently switch the crew off for good."""
    if not isinstance(snapshot, dict) or not snapshot:
        return False, "couldn't read the usage gauge — running anyway"
    readings = {name: snapshot.get(key) for name, key in
                (("session window", "session_pct"), ("week", "week_pct"))
                if isinstance(snapshot.get(key), (int, float))}
    if not readings:
        return False, "the usage gauge had no percentages — running anyway"
    name, percent = max(readings.items(), key=lambda item: item[1])
    if percent >= ALLOWANCE_STOP_PERCENT:
        return True, (f"your Claude allowance is {percent}% used ({name}) — "
                      f"skipping tonight so the day keeps its share")
    return False, f"allowance {percent}% used ({name})"


# --- the inputs ---------------------------------------------------------------

# Renamed route segments fold into the place they are now, the same table as
# frontend/src/features/terrain/usageRanking.ts ALIASES. Keep the two equal.
ALIASES = {"bots": "observatory", "reading-room": "observatory", "atlas": "observatory"}

# How much of one card goes into the brief and onto the morning card. A card
# is usually a sentence or two; the cap only stops one pasted wall of text
# from crowding out the rest of the day.
CARD_CHARS = 1200


def her_cards(conn, day):
    """Her own live cards from one journal day, oldest first: [{id, said_at,
    body}]. Only `who = 'B'` — the Keeper's and the system's cards are not
    her words. Deleted cards are left out by live_cards."""
    import journalcards
    rows = journalcards.live_cards(conn, "day = ? AND who = 'B'", (day,))
    return [{"id": row["id"], "said_at": row["said_at"], "body": row["body"][:CARD_CHARS]}
            for row in rows if (row.get("body") or "").strip()]


def _journal_conversations(conn):
    """The conversation ids that are journaling with the Keeper, so their
    Observatory time counts as Journal (build log #38): the Keeper's own
    sessions (`is_keeper`), Personal-room Keeper sessions, and any session
    with a journaled turn."""
    rows = conn.execute(
        "SELECT id FROM sessions WHERE is_keeper = 1 OR (lane = 'personal' AND bot = 'keeper')"
        " UNION SELECT DISTINCT session_id FROM session_turns WHERE journaled = 1").fetchall()
    return {row[0] for row in rows}


def _place(tab, conv, journaling):
    """Which place a stretch of attention belongs to, after folding renames
    and counting Keeper conversations as the Journal."""
    tab = ALIASES.get(tab, tab)
    if tab == "observatory" and conv and conv in journaling:
        return "journal"
    return tab


def usage_summary(conn, day):
    """Active minutes and taps per place, for `day` and the 7 days ending on
    it: {"day": {place: {"minutes", "taps"}}, "week": {...}}.

    Minutes come from attention_segments (attentionstore.py: stretches of
    active looking, with a start and an end); taps and page opens from
    ui_events (uieventstore.py), which only tracked controls emit, so they
    are the thinner signal and ride beside the minutes."""
    first = (date.fromisoformat(day) - timedelta(days=6)).isoformat()
    journaling = _journal_conversations(conn)
    summary = {"day": {}, "week": {}}

    def bucket(window, place):
        return summary[window].setdefault(place, {"minutes": 0.0, "taps": 0})

    # Sum the minutes per place, for both windows in one pass.
    for tab, conv, started, ended, seg_day in conn.execute(
            "SELECT tab, conv, started, ended, day FROM attention_segments"
            " WHERE day BETWEEN ? AND ?", (first, day)):
        try:
            minutes = (datetime.fromisoformat(ended)
                       - datetime.fromisoformat(started)).total_seconds() / 60
        except (TypeError, ValueError):
            continue
        place = _place(tab, conv, journaling)
        bucket("week", place)["minutes"] += minutes
        if seg_day == day:
            bucket("day", place)["minutes"] += minutes
    # Count the taps per place the same way.
    for tab, conv, event_day in conn.execute(
            "SELECT tab, conv, day FROM ui_events WHERE kind = 'click'"
            " AND day BETWEEN ? AND ?", (first, day)):
        place = _place(tab, conv, journaling)
        bucket("week", place)["taps"] += 1
        if event_day == day:
            bucket("day", place)["taps"] += 1
    for window in summary.values():
        for counts in window.values():
            counts["minutes"] = round(counts["minutes"])
    return summary


def summary_lines(summary):
    """The usage summary as a few plain lines for the brief, busiest first."""
    lines = []
    for window, label in (("day", "Yesterday"), ("week", "Last 7 days")):
        places = sorted(summary.get(window, {}).items(),
                        key=lambda item: (-item[1]["minutes"], -item[1]["taps"], item[0]))
        shown = [f"{place} {counts['minutes']} min" + (f", {counts['taps']} taps" if counts["taps"] else "")
                 for place, counts in places if counts["minutes"] or counts["taps"]]
        lines.append(f"{label}: " + ("; ".join(shown) if shown else "nothing recorded"))
    return "\n".join(lines)


# --- the planner --------------------------------------------------------------

# Most changes a night may propose. The worker loop's MAX_NOTES caps what is
# worked; this caps what is accepted from the planner, so a confused planner
# can't fill the queue.
MAX_REQUESTS = 2
REQUESTS_FILE = "requests.json"

PLANNER_BRIEF = """You are the night crew's planner. You choose what, if anything, gets built tonight.

The owner journals every day. Below are the cards SHE wrote on {day}, and a
short summary of which pages of her app she actually used. Most of her cards
are about her life, not the app: leave those alone completely. You are looking
only for things she said about the APP ITSELF: a wish ("I want the X to Y"), a
complaint ("this is annoying", "the button is too small"), a bug she hit.

PICK AT MOST {max_requests} small app changes she clearly asked for or complained
about. Rules:
- Only what she actually said about the app. Never invent a want she didn't
  voice, and never act on anything about her life, health or people.
- Small: one page, a few files at most. Something big or vague is not for
  tonight.
- Lean toward the places she actually uses (the summary below).
- Never: her data, login, the agent machinery, the night crew itself.
- "No change tonight" is a good answer, and the usual one. A wrong guess
  ships live to her app while she sleeps.

THE USAGE SUMMARY
{usage}

HER CARDS FROM {day} (id, then her words)
{cards}

WHAT TO WRITE. Your folder is {room}. Write the file {room}/{requests_file}
with the Write tool, as JSON:

  {{"requests": [{{"change": "<what to change, in one or two plain sentences, specific enough for a builder who hasn't read her cards>",
                  "cards": ["<the card id(s) above it came from>"]}}]}}

Write it even when you pick nothing: {{"requests": []}}. You may read the app's
code at {skeleton} to check a change is real and small; do not change anything
outside your folder. Then end your turn with one line saying what you picked.
"""


def planner_brief(day, cards, summary, room, skeleton):
    card_text = "\n\n".join(f"[{card['id']}]\n{card['body']}" for card in cards) or "(none)"
    return PLANNER_BRIEF.format(day=day, max_requests=MAX_REQUESTS, usage=summary_lines(summary),
                                cards=card_text, room=room, requests_file=REQUESTS_FILE,
                                skeleton=skeleton)


def read_requests(path, log=print):
    """The planner's file, read defensively: a missing or malformed file is
    an empty night, logged, never an exception."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        log("planner wrote no requests file")
        return []
    except (OSError, ValueError) as error:
        log(f"planner's requests file is unreadable: {type(error).__name__}: {error}")
        return []
    items = raw.get("requests") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        log("planner's requests file has no requests[] list")
        return []
    return items


def validate_requests(items, card_ids, log=print):
    """The requests worth keeping: each with a plain `change` and at least one
    card, every one of which was among the cards it was given. At most
    MAX_REQUESTS survive, in the planner's order. Everything dropped is logged
    with why."""
    known, kept = set(card_ids), []
    for number, item in enumerate(items, 1):
        if not isinstance(item, dict):
            log(f"request {number} dropped: not an object")
            continue
        change = str(item.get("change") or "").strip()
        cards = item.get("cards")
        if not change:
            log(f"request {number} dropped: no change described")
            continue
        if not (isinstance(cards, list) and cards and all(isinstance(c, str) for c in cards)):
            log(f"request {number} dropped: it cites no cards")
            continue
        unknown = [card for card in cards if card not in known]
        if unknown:
            log(f"request {number} dropped: cites card(s) it was never given: {', '.join(unknown)}")
            continue
        if len(kept) >= MAX_REQUESTS:
            log(f"request {number} dropped: over the limit of {MAX_REQUESTS} a night")
            continue
        kept.append({"change": change[:600], "cards": list(dict.fromkeys(cards))})
    return kept


def cards_already_worked(runs):
    """Every card id an earlier night already built from (any run, dismissed or
    not), so the same words never produce a second attempt."""
    worked = set()
    for run in runs or []:
        if isinstance(run, dict):
            worked.update(run.get("source_cards") or [])
    return worked


def as_queue_row(request, cards_by_id):
    """One valid request as the queue row the night loop works: `text` is the
    change plus her own words, quoted from the cards themselves. The id is
    stable for a set of cards, so its branch name is too."""
    quotes = [{"card": card_id, "text": cards_by_id[card_id]["body"]}
              for card_id in request["cards"]]
    quoted = "\n".join(f'  [{q["card"]}] "{q["text"]}"' for q in quotes)
    digest = hashlib.sha1("|".join(sorted(request["cards"])).encode()).hexdigest()[:10]
    return {"id": f"day-{digest}", "tab": "day", "source": "day",
            "request": request["change"], "source_cards": request["cards"], "quotes": quotes,
            "text": f"{request['change']}\n\nWhat she wrote in her journal:\n{quoted}"}

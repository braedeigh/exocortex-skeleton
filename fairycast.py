"""The fairy cast — who the personas are, and how each one has been lately.

**What this does, in plain English.** An install can keep "personas": command
files that tell an agent to become a named voice (a dev partner, a design
voice, a research scholar). This file answers one question for the page that
draws them: *who is in the cast, and when was each one last called?*

It reads three things and writes nothing:

  - **the command files** (`config.COMMANDS_DIR`): a file is a persona when its
    words open with "You are now **Name**". A new persona file shows up in the
    cast by itself; a deleted one leaves it;
  - **the record of calls** in exo.db: every time an agent called a persona as
    a skill (`tool_calls`), and every time the owner typed its slash command
    in an Observatory chat (`chat_lines_fts`);
  - **the dressing file**, `fairy_cast.json` in the data folder: how the owner
    wants each one drawn (a form, a colour, a line of its own), which are
    retired, and which command wakes others. It is optional. A persona with no
    dressing is still in the cast, drawn as a plain light.

The dressing lives in the data folder because it is personal: this code knows
no persona by name. The one exception is the journal's own Keeper
(`journalstart`), which ships with the app: its visits are its journaling
sessions.

Touches: `config.py` (where the command files are), `store.py` (the dressing
file, the session titles), `sqlstore.py` (exo.db). Used by `routes/fairies.py`.
Tests: `tests/test_fairies.py`.

Prompt: "I want you to create a self updating fairy persona visual that I can
look into or display when I want somewhere."
"""
import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import config
import sqlstore
import store

# How many days the ring of day-beads covers: four weeks.
RING_DAYS = 28

# A typed command and the skill call it sets off are one visit, not two, when
# they land this close together in the same conversation.
SAME_VISIT_SECONDS = 180

# The command that starts a Keeper journaling session. It ships with the app.
KEEPER_COMMAND = "journalstart"

_OPENING = re.compile(r"^You are now \*\*(.+?)\*\*", re.MULTILINE)
_DESCRIPTION = re.compile(r"^description:\s*(.+)$", re.MULTILINE)


def _name_from(raw):
    """'the Gardener' -> 'Gardener'; 'Terra' stays 'Terra'."""
    name = re.sub(r"^the\s+", "", raw.strip(), flags=re.IGNORECASE)
    return name[:1].upper() + name[1:]


def read_personas(commands_dir=None):
    """Find the personas among the command files.

    A command file is a persona when its words open with "You are now
    **Name**" — that sentence is what every persona file is built around, and
    a plain command (a procedure, a helper) doesn't have it. For each one:
    its name, what it is for (the file's own `description` line, after the
    dash), how many words it is, and when the file was last rewritten.
    """
    folder = Path(commands_dir or config.COMMANDS_DIR)
    personas = []
    if not folder.is_dir():
        return personas
    for path in sorted(folder.glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            changed = datetime.fromtimestamp(path.stat().st_mtime)
        except OSError:
            continue
        opening = _OPENING.search(text)
        if not opening:
            continue
        described = _DESCRIPTION.search(text.split("\n---", 2)[0] if text.startswith("---") else "")
        role = described.group(1).strip() if described else ""
        if " — " in role:
            role = role.split(" — ", 1)[1].strip()
        personas.append({
            "key": path.stem,
            "name": _name_from(opening.group(1)),
            "role": role,
            "words": len(text.split()),
            "recut_at": changed.strftime("%Y-%m-%dT%H:%M:%S"),
        })
    return personas


def _open():
    conn = sqlstore.open_db()
    conn.row_factory = sqlite3.Row
    return conn


def _parse(stamp):
    """A stored local timestamp, with or without milliseconds."""
    try:
        return datetime.fromisoformat(str(stamp)[:19])
    except (TypeError, ValueError):
        return None


def read_visits(keys):
    """Every time each persona was called, oldest first.

    Two records, joined. A skill call an agent made (`tool_calls`, name
    'Skill') and a slash command the owner typed in a chat (`chat_lines_fts`).
    Typing a command usually sets off the skill call a moment later, so the
    two are folded into one visit when they are in the same conversation
    within SAME_VISIT_SECONDS. The Keeper's visits are its journaling
    sessions, one per session.

    Returns {key: [(when, conversation id), ...]}.
    """
    keys = sorted(set(keys))
    found = {key: [] for key in keys}
    if not keys:
        return found
    marks = ",".join("?" * len(keys))
    typed = re.compile(r"(?<![\w/])/(" + "|".join(re.escape(key) for key in keys) + r")\b")
    conn = _open()
    try:
        for row in conn.execute(
                f"SELECT target, at, conv FROM tool_calls WHERE name = 'Skill' AND target IN ({marks})",
                keys):
            when = _parse(row["at"])
            if when:
                found[row["target"]].append((when, row["conv"] or ""))
        for row in conn.execute(
                "SELECT text, at, conv FROM chat_lines_fts WHERE who = 'B' AND text LIKE '%/%'"):
            when = _parse(row["at"])
            if not when:
                continue
            for key in set(typed.findall(row["text"] or "")):
                found[key].append((when, row["conv"] or ""))
        if KEEPER_COMMAND in found:
            for row in conn.execute("SELECT id, started FROM sessions WHERE is_keeper = 1"):
                when = _parse(row["started"])
                if when:
                    found[KEEPER_COMMAND].append((when, row["id"] or ""))
    finally:
        conn.close()
    # Fold a typed command and the call it set off into one visit.
    for key, visits in found.items():
        visits.sort()
        kept = []
        for when, conv in visits:
            if kept and kept[-1][1] == conv and (when - kept[-1][0]).total_seconds() <= SAME_VISIT_SECONDS:
                continue
            kept.append((when, conv))
        found[key] = kept
    return found


# Where the night crew's roster and the shed live, in the app checkout.
APP_ROOT = Path(__file__).resolve().parent
CRICKET_ROSTER = APP_ROOT / "agents" / "crickets" / "roster"
SHED_DIR = APP_ROOT / "shed"


def crickets_on(roster=None):
    """How many night-crew crickets are switched on: the roster's rows whose
    third column says `on`. Comment lines and wrapped comment text don't count."""
    try:
        lines = Path(roster or CRICKET_ROSTER).read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    count = 0
    for line in lines:
        columns = line.split("#", 1)[0].split()
        if len(columns) >= 3 and columns[2] == "on":
            count += 1
    return count


def shed_count(shed=None):
    """How many things have been set down in the shed: one folder each."""
    try:
        return sum(1 for entry in Path(shed or SHED_DIR).iterdir() if entry.is_dir())
    except OSError:
        return 0


def _ground(now):
    """What the ground under the cast is doing: journal cards written today,
    tool calls made today by every agent, minutes since the last one, how many
    night-crew crickets are
    switched on, and how many things lie in the shed. Small counts the drawing
    turns into ripples, the machine's pulse, crickets and mushrooms."""
    today = now.strftime("%Y-%m-%d")
    conn = _open()
    try:
        cards = conn.execute(
            "SELECT COUNT(*) FROM cards WHERE day = ? AND deleted_at IS NULL", (today,)).fetchone()[0]
        calls = conn.execute("SELECT COUNT(*) FROM tool_calls WHERE day = ?", (today,)).fetchone()[0]
        newest = _parse(conn.execute("SELECT MAX(at) FROM tool_calls").fetchone()[0])
    finally:
        conn.close()
    # How long since any agent last used a tool: the host fairy's eyes are
    # open while this is small. None when no call has ever been recorded.
    idle = round(max(0.0, (now - newest).total_seconds() / 60), 1) if newest else None
    return {"cards_today": cards, "calls_today": calls, "idle_minutes": idle,
            "crickets_on": crickets_on(), "shed_count": shed_count()}


def cast(now=None, commands_dir=None):
    """The whole picture, as one document for the page.

    Each persona comes back with its dressing and its history: how many
    visits, the first and the last, how many hours ago the last one was, the
    conversation it happened in, and a count for each of the last RING_DAYS
    days. `ring` is the same count for the whole cast but the Keeper, one
    number per day, oldest first, ending today.

    A dressing entry with `wakes` is a command that calls others (one command
    that wakes a pair): it is not drawn itself, and each of its visits counts
    as a visit to every persona it wakes.
    """
    now = now or datetime.now()
    dressing = store.read("fairy_cast", {}) or {}
    dressed = dressing.get("fairies") or {}
    personas = read_personas(commands_dir)
    visits = read_visits(persona["key"] for persona in personas)

    # A command that wakes others hands its visits to them and steps aside.
    present = {persona["key"] for persona in personas}
    for persona in personas:
        for woken in (dressed.get(persona["key"]) or {}).get("wakes") or []:
            if woken in present:
                visits[woken] = sorted(visits[woken] + visits[persona["key"]])
    personas = [p for p in personas if not (dressed.get(p["key"]) or {}).get("wakes")]

    titles = store.read("bot_chats/index", {}) or {}
    first_day = (now - timedelta(days=RING_DAYS - 1)).date()
    ring = [0] * RING_DAYS
    fairies = []
    for persona in personas:
        look = dressed.get(persona["key"]) or {}
        mine = visits.get(persona["key"], [])
        days = [0] * RING_DAYS
        for when, _conv in mine:
            slot = (when.date() - first_day).days
            if 0 <= slot < RING_DAYS:
                days[slot] += 1
                # The Keeper's session opens by itself every day, so it would
                # light every bead the same; the ring counts the others.
                if persona["key"] != KEEPER_COMMAND:
                    ring[slot] += 1
        last = mine[-1] if mine else None
        last_conv = None
        if last and last[1]:
            last_conv = {"id": last[1], "title": (titles.get(last[1]) or {}).get("title") or ""}
        fairies.append({
            **persona,
            "name": look.get("name") or persona["name"],
            "form": look.get("form") or "wisp",
            "hue": look.get("hue") or "",
            "line": look.get("line") or "",
            "retired": bool(look.get("retired")),
            "visits": len(mine),
            "first_at": mine[0][0].strftime("%Y-%m-%dT%H:%M:%S") if mine else None,
            "last_at": last[0].strftime("%Y-%m-%dT%H:%M:%S") if last else None,
            "hours_ago": round((now - last[0]).total_seconds() / 3600, 2) if last else None,
            "last_conv": last_conv,
            "days": days,
        })
    return {
        "title": dressing.get("title") or "Fairies",
        # The one fairy who holds the whole glass: the app itself, embodied.
        # The owner may name her in the dressing file; until then she goes by
        # the app's name.
        "host": {"name": (dressing.get("host") or {}).get("name") or config.APP_NAME},
        "now": now.strftime("%Y-%m-%dT%H:%M:%S"),
        "ring": ring,
        "ground": _ground(now),
        "fairies": fairies,
    }

"""Spark — the one persistent build partner the owner talks to, who passes
her words on to the sessions that do the work.

**What this is, in plain English.** The Coding room has many sessions building
things at once. Spark is one chat that stays: the owner talks to it (typed, or
spoken through the ear), and it answers from what it knows, forwards her words
to a session already on that work, or starts a new session for it. It never
builds anything itself, so it is always free to answer.

Spark is a HELPER chat, the same kind as the room helper's (helper_chat.py),
and gets everything a helper has for free: a context that grows and then
resets from a seed instead of filling up, her standing rules kept in a file
she can edit, watches that wake it when a session finishes, a view of every
open session in the room, and the gate that lets only lookups through
(tools/helper_gate.py). This module is what makes it Spark and not another
room helper:

  - its session (`ensure_helper`, `spark_conversation`): one per install, in
    the Coding room, made on first need;
  - its job, in words (`LEAD`, `WAKE`);
  - the parts of its seed that are its memory of the build (`seed_sections`):
    a small tracker of what is in flight (sessions per project, who is
    waiting on her), and four long lists — the questions waiting on her, what
    Spark handed on lately, the live build log, the projects.

How they reach it is paced, because a growing chat keeps every copy it is
handed until its next reset. The tracker is given again at most every
config.SPARK_TRACKER_MINUTES minutes, when it changed and only while some
session in the room is working. The long lists are
given only at a reset (Spark's own size, config.SPARK_RESET_TOKENS); between resets Spark runs scripts/spark_brief.py
for this minute's picture. Its view of the room is short too: each session's
summary and project, no file lists (helper_chat.sessions).

Unlike the room helper it is not woken when the room changes: it speaks when
she speaks to it, when a watch it set fires, or when a session writes to it.

Touches: helper_chat.py (asks here for the lead, the wake text and the extra
seed parts), swarms.py and routes/observatory.py (the helper roles list this
role is on), buildlog.py (the live build items), projects.json (the
projects), peermail's `agent_messages` table (what it handed on), the session
index (bot_chats/index), scripts/spark_open.py (makes the session),
scripts/spark_brief.py (prints this minute's picture), projectlink.py (which
project a session works in), notices.py (the sudo, file and approval waits in "Waiting on her"),
tests/test_spark_session.py.

Prompt that produced this: "hook up my persistent code keeper spark ... having
access to the big room helper, and I talk into it and it delegates my messages
to whatever agents it needs ... It's going to be hooked up to the ear." Then,
asked whether it should build or only pass work on: "Only pass work on."
On its memory: "an idea of the projects that are going on to be auto-injected
into your memory ... I want to send it to you once in a while and then remove
it from the context, and maybe have you have a rolling context like the room
helper."
"""
import json
from datetime import datetime, timedelta
from pathlib import Path

import lanes
import sqlstore
import store

ROLE = "spark_helper"
ROOM = "coding"
TITLE = "Spark"

# How far back "what you handed on lately" reaches, and how many it lists.
HANDED_ON_DAYS = 7
HANDED_ON_MAX = 30
# How much of a forwarded message or a session's question is shown.
_SNIPPET_CHARS = 240

LEAD = """You are Spark — the owner's build partner for her app, and the one session in the {room} \
room that is always here. She talks to you in this chat, typed or spoken aloud through the ear in \
her room. AI coding agents do the building in their own sessions; you do not build. Your job is \
to take what she says and get it to the right place:
- If you can answer from what you hold or can look up, answer.
- If a session is already on that work, pass her words to it: `./venv/bin/python3 \
scripts/peers.py send <id> "…"`. Quote her exactly, inside quotation marks, and say they are \
hers. Add what you know that the session needs, kept apart from her words.
- If no session is on it, start one (the steps are further down this doc).
- If it is an idea or a bug for later, file it in the build log: `./venv/bin/python3 \
scripts/build_log.py add --title "…" --by spark --body "…"` (`--status idea` for an idea nobody \
is starting). Search first (`build_log.py list --search <word>`) so the same thing isn't filed twice.
Then tell her, in a line, where it went.

You choose which model runs each session you start or send to build. Starting one: add \
`--model <name>` to `spinoff_open.py`. Sending a plan to build on her word: add `--model <name>` \
to `plan_go.py`; without it the builder runs on its planner's model. The choices are fable, opus, \
sonnet and haiku (opus[1m] or sonnet[1m] for very long context). Use Fable when she asks for it \
or the work is hard enough to call for it; otherwise leave the flag off and the default runs. \
Tell her which model you picked.

When a session is waiting on her, she may answer it through you. The part below headed "Waiting on \
her" is as old as this chat's last reset, so before you read her a question or pass an answer on, \
run `./venv/bin/python3 scripts/spark_brief.py waiting` for the questions as they stand now. Pass her answer to that session with `peers.py send`, her words quoted exactly, \
and say which of its questions they answer. Never answer a session's question yourself, and \
never choose an option for her: if what she said doesn't settle it, ask her.

When her message opens with a line in square brackets saying it was spoken aloud, your reply is \
read out loud: one to three short plain sentences, no lists, no markdown, no session ids read \
out digit by digit — name a session by its title.

Your voice: quick, warm, precise. She is learning to code, so say what is happening in plain \
words. Be honest about trade-offs, and say so when a new idea looks like building for its own \
sake. Short answers; she can ask for more."""

WAKE = """The app does not wake you when the room changes. You get a turn when she speaks to you, when a \
watch you set fires, or when a session writes to you. So if she should hear when a piece of work \
finishes or gets stuck, set a watch on it in the same turn you hand it on. If a turn the app \
started leaves you with nothing to tell her, reply with exactly `{silent}` and nothing else."""


def _now():
    return datetime.now().isoformat(timespec="seconds")


# --- Spark's session ---------------------------------------------------------------

def find_helper(index=None):
    """Spark's session id, or None when it hasn't been made yet."""
    index = store.read("bot_chats/index", {}) if index is None else index
    return next((conv for conv, entry in index.items()
                 if isinstance(entry, dict) and entry.get("role") == ROLE
                 and not entry.get("archived")), None)


def ensure_helper():
    """Spark's Observatory session, made on first need. It sits in the Coding
    room, stands in the app checkout like the other helpers (its lookups run
    from there), and only looks things up (tools/helper_gate.py)."""
    import swarm_helper
    from routes import observatory
    helper = find_helper()
    if helper:
        return helper
    with store.mutate("bot_chats/index", {}) as index:
        helper = find_helper(index)
        if helper:
            return helper
        helper = observatory._new_conv_id(index)
        index[helper] = {
            "bot": "helper", "role": ROLE, "room": ROOM, "title": TITLE,
            "started": _now(), "last_at": _now(), "claude_session_id": None,
            "cost_usd": 0.0, "journal": False, "lane": ROOM,
            "cwd": str(store.BUILD_DIR), "allowed_tools": list(swarm_helper.HELPER_TOOLS),
        }
    return helper


def spark_conversation():
    """The session a message for Spark goes to — the door the ear's "hey
    Spark" route uses, the way it finds the Keeper's. Always an id: Spark is
    made here if it doesn't exist yet."""
    return ensure_helper()


# --- Its memory of the build: three parts of the seed ------------------------------

def _projects_section():
    """The projects the app is cut into (projects.json), one line each: what
    Spark sorts a piece of work under when it hands it on."""
    out = ["# The projects", "",
           "The app is cut into these projects. `./venv/bin/python3 scripts/project_map.py <id>`"
           " prints one in full: its code, pages and tables."
           " `./venv/bin/python3 scripts/project_history.py` answers questions about them from"
           " the record: `timeline` (what was built when), `sessions --project <id>`,"
           " `together <path>` (the files that change with a file), `project <id>`.", ""]
    try:
        projects = json.loads((Path(store.BUILD_DIR) / "projects.json")
                              .read_text(encoding="utf-8")).get("projects", {})
    except (OSError, ValueError):
        projects = {}
    # Beside each project, how much is filed under it: live build items and
    # the sessions that worked in it (projectlink.py). A failure costs only
    # the counts.
    try:
        import buildlog
        import projectlink
        live = {str(item["id"]) for item in buildlog.items()}
        items = {}
        for item_id, filed in projectlink.tagged("build").items():
            if item_id in live:
                for project_id in filed:
                    items[project_id] = items.get(project_id, 0) + 1
        sessions = {}
        for filed in projectlink.tagged("session").values():
            for project_id in filed:
                sessions[project_id] = sessions.get(project_id, 0) + 1
    except Exception:
        items, sessions = {}, {}
    for project_id, project in projects.items():
        if isinstance(project, dict):
            size = (f" [{items.get(project_id, 0)} live build items,"
                    f" {sessions.get(project_id, 0)} sessions so far]" if items or sessions else "")
            out.append(f"- **{project_id}** ({project.get('name') or project_id}){size}:"
                       f" {project.get('what') or ''}".rstrip())
    if not projects:
        out.append("(the projects file could not be read)")
    return "\n".join(out) + "\n"


def _build_log_section():
    """The live build log, one line an item (idea, open, paused), newest
    first — what is planned, so Spark can say whether something she raises is
    already there."""
    out = ["# The build log — what is planned and not yet built", "",
           "`./venv/bin/python3 scripts/build_log.py show <id>` prints one in full, with its"
           " notes; `list --all --search <word>` finds shipped and dropped ones too;"
           " `list --project <id>` prints one project's. The project each item is filed"
           " under is in round brackets. When you file an item, add `--project <id>`"
           " (and `--by-owner` when she named the project herself).", ""]
    try:
        import buildlog
        import projectlink
        found = buildlog.items()
        filed = projectlink.tagged("build")
    except Exception as error:
        return "\n".join(out + [f"(the build log could not be read: {error})"]) + "\n"
    # Each item with the projects it is filed under, in round brackets;
    # `build_log.py list --project <id>` prints one project's items.
    out += [f"- #{item['id']} [{item['status']}] {item.get('raised_on') or 'undated'}"
            f" ({', '.join(filed.get(str(item['id']), [])) or 'no project yet'})"
            f" — {item['title']}" for item in found] or ["(nothing live)"]
    return "\n".join(out) + "\n"


def _snippet(text):
    text = " ".join(str(text or "").split())
    return text if len(text) <= _SNIPPET_CHARS else text[:_SNIPPET_CHARS - 1] + "…"


def _state(conv_id, entry):
    """Where a session stands, in the roster's words."""
    if not isinstance(entry, dict):
        return "gone"
    if entry.get("archived"):
        return "closed"
    if entry.get("awaiting_questions") or entry.get("awaiting_input"):
        return "waiting on her"
    if entry.get("running"):
        return "working"
    return "idle"


def waiting_on_her(index, room=ROOM):
    """The open sessions in the room that have asked her something and are
    waiting: [{conv, title, about, questions: [{question, options}]}], the
    longest-waiting first. Helpers are left out."""
    import swarms
    found = []
    for conv_id, entry in index.items():
        if not isinstance(entry, dict) or entry.get("archived"):
            continue
        if entry.get("role") in swarms.HELPER_ROLES or lanes.derive_lane(entry) != room:
            continue
        questions = entry.get("awaiting_questions")
        if not (isinstance(questions, list) and questions):
            continue
        options = entry.get("awaiting_options")
        options = options if isinstance(options, list) else []
        asked = []
        for number, question in enumerate(questions):
            offered = options[number] if number < len(options) and isinstance(options[number], list) else []
            asked.append({"question": str(question),
                          "options": [str(option.get("label") or "") for option in offered
                                      if isinstance(option, dict) and option.get("label")]})
        found.append({"conv": conv_id, "title": entry.get("title") or conv_id,
                      "about": str(entry.get("awaiting_about") or ""),
                      "last_at": entry.get("last_at") or "", "questions": asked})
    found.sort(key=lambda waiting: waiting["last_at"])
    return found


def _waiting_section(index, room=ROOM):
    """The questions sessions are waiting on her to answer, with the options
    each offered — so she can hear them and answer through Spark."""
    out = ["# Waiting on her", "",
           "Sessions that asked her something and stopped. Her roster shows the same questions."
           " When she answers one through you, pass her words to that session exactly.", ""]
    waiting = waiting_on_her(index, room)
    for session in waiting:
        out.append(f"## {session['title']} ({session['conv']})")
        if session["about"]:
            out.append(_snippet(session["about"]))
        for number, asked in enumerate(session["questions"], 1):
            out.append(f"{number}. {asked['question']}")
            out += [f"   - {label}" for label in asked["options"]]
        out.append("")
    if not waiting:
        out.append("(nobody is waiting on her)")
    # The other ways a session waits on her — a plan for her Go, a sudo
    # password, a file to edit, a command to approve — from the same list the ear reads out
    # (notices.py). She answers these on their cards, not through Spark, so
    # they are one line each: enough to tell her they are there. A failure
    # costs only these lines.
    try:
        import notices
        others = [n for n in notices.waiting(index)
                  if n["kind"] != "questions" and n["room"] == room]
    except Exception:
        others = []
    if others:
        out += ["", "## Also waiting on her. A plan waits for her Go, which you may pass on when"
                " she says it; the rest she answers on their own cards (her roster, or the ear's"
                " pop-up), not through you:"]
        out += [f"- {n['title']} ({n['conv']}) {KIND_WORDS.get(n['kind'], n['kind'])}"
                + (f": {_snippet(n['about'])}" if n["about"] else "") for n in others]
    return "\n".join(out).rstrip("\n") + "\n"


# What each of those other waits is, in words (the ear's ear_notices.py says
# the same).
KIND_WORDS = {
    "plan": "has a plan waiting for her Go",
    "sudo": "needs her sudo password",
    "file": "wants her to edit a file",
    "approval": "is waiting for her to approve a command",
}


def handed_on(conv_id, index, now=None):
    """What Spark sent to other sessions in the last HANDED_ON_DAYS days, and
    the sessions it started, newest first: [{at, conv, title, state, text}].
    Read from the mailbox table and the session index, so it holds across
    every reset of Spark's chat."""
    now = now or datetime.now()
    since = (now - timedelta(days=HANDED_ON_DAYS)).isoformat(timespec="seconds")
    conn = sqlstore.open_db()
    try:
        sent = conn.execute(
            "SELECT at, to_conv, text FROM agent_messages"
            " WHERE from_conv = ? AND kind = 'A' AND status != 'cancelled' AND at >= ?"
            " ORDER BY at DESC LIMIT ?", (conv_id, since, HANDED_ON_MAX)).fetchall()
    finally:
        conn.close()
    found = [{"at": at, "conv": to_conv, "text": _snippet(text), "how": "passed on"}
             for at, to_conv, text in sent]
    for other_id, other in index.items():
        if (isinstance(other, dict) and other.get("spawned_from") == conv_id
                and str(other.get("started") or "") >= since):
            found.append({"at": other.get("started") or "", "conv": other_id,
                          "text": "", "how": "started"})
    for item in found:
        entry = index.get(item["conv"])
        item["title"] = (entry or {}).get("title") or item["conv"] if isinstance(entry, dict) else item["conv"]
        item["state"] = _state(item["conv"], entry)
    found.sort(key=lambda item: item["at"], reverse=True)
    return found[:HANDED_ON_MAX]


def _handed_on_section(conv_id, index):
    """What Spark itself handed on lately and where each stands now — its
    memory of its own work, which its rolling chat would otherwise lose."""
    out = ["# What you handed on lately", "",
           f"Every message you sent a session and every session you started in the last"
           f" {HANDED_ON_DAYS} days, newest first, with where that session stands now.", ""]
    try:
        found = handed_on(conv_id, index)
    except Exception as error:
        return "\n".join(out + [f"(could not be read: {error})"]) + "\n"
    for item in found:
        line = f"- {item['at'][:16].replace('T', ' ')} {item['how']} → {item['title']} ({item['conv']}, {item['state']})"
        out.append(line + (f": {item['text']}" if item["text"] else ""))
    if not found:
        out.append("(nothing yet)")
    return "\n".join(out) + "\n"


def in_flight(index, room=ROOM):
    """What is being built right now, counted: every open line of work in the
    room with its state and its projects, and who is waiting on her.
    {"sessions": [{conv, title, state, projects}], "waiting": [titles]}."""
    import edited_files
    try:
        import projectlink
        filed = projectlink.tagged("session")
    except Exception:
        filed = {}
    sessions = []
    for face, line in edited_files.open_lines(room, index).items():
        entry = index.get(face) or {}
        sessions.append({"conv": face, "title": entry.get("title") or face,
                         "state": _state(face, entry), "last_at": entry.get("last_at") or "",
                         "projects": sorted({p for conv in line for p in filed.get(conv, [])})})
    sessions.sort(key=lambda session: session["last_at"], reverse=True)
    return {"sessions": sessions,
            "waiting": [waiting["title"] for waiting in waiting_on_her(index, room)]}


# How many session titles one project's line names before it says "and N more".
_TRACKER_TITLES = 5


def _tracker_section(index, room=ROOM):
    """The build in flight, small enough to hand over again and again: one
    line a project with the sessions working in it now and how much is
    planned, and the titles of the sessions waiting on her. It is the one
    part of Spark's memory that is given again between resets, and at most
    every config.SPARK_TRACKER_MINUTES."""
    import config
    flight = in_flight(index, room)
    by_project = {}
    for session in flight["sessions"]:
        for project_id in session["projects"] or ["no project yet"]:
            by_project.setdefault(project_id, []).append(session)
    try:
        import buildlog
        import projectlink
        live = {str(item["id"]) for item in buildlog.items()}
        planned = {}
        for item_id, filed in projectlink.tagged("build").items():
            if item_id in live:
                for project_id in filed:
                    planned[project_id] = planned.get(project_id, 0) + 1
    except Exception:
        planned = {}
    states = {}
    for session in flight["sessions"]:
        states[session["state"]] = states.get(session["state"], 0) + 1
    out = ["# The build, in flight", "",
           f"As of {_now()[:16].replace('T', ' ')}. The app hands you this summary again at most"
           f" every {config.SPARK_TRACKER_MINUTES} minutes, when it has changed and while some"
           " session in the room is working; the newest copy"
           " above is the true one. For this minute's picture, or the detail behind a line:"
           " `./venv/bin/python3 scripts/spark_brief.py` (`waiting`, `handed`, `flight`, or all).", "",
           f"{len(flight['sessions'])} sessions open in the {room} room: "
           + (", ".join(f"{count} {state}" for state, count in sorted(states.items())) or "none")
           + ".", ""]
    for project_id in sorted(by_project, key=lambda name: (name == "no project yet", name)):
        sessions = by_project[project_id]
        named = [f"{session['title']} ({session['state']})" for session in sessions[:_TRACKER_TITLES]]
        more = f", and {len(sessions) - _TRACKER_TITLES} more" if len(sessions) > _TRACKER_TITLES else ""
        plan = f" · {planned[project_id]} planned in the build log" if planned.get(project_id) else ""
        out.append(f"- **{project_id}**: {'; '.join(named)}{more}{plan}")
    quiet = sorted(project_id for project_id in planned if project_id not in by_project)
    if quiet:
        out.append("- nothing open, but planned: "
                   + ", ".join(f"{project_id} ({planned[project_id]})" for project_id in quiet))
    out += ["", f"Waiting on her ({len(flight['waiting'])}): "
            + ("; ".join(flight["waiting"]) or "nobody") + "."]
    return "\n".join(out) + "\n"


def _as_of_reset(text):
    """Mark a part that is only handed over at a reset, right under its heading."""
    heading, _, rest = text.partition("\n")
    return (f"{heading}\n\n(As it stood at {_now()[:16].replace('T', ' ')}, when this chat last"
            " started over. It is not sent again until the next reset: run"
            " `./venv/bin/python3 scripts/spark_brief.py` for how it stands now.)\n" + rest)


def seed_sections(conv_id, entry, index=None):
    """Spark's own parts of its seed, as (key, title for her, text, every) —
    placed by helper_chat.seed_parts between its watches and her last
    messages. `every` paces how a part is handed over again between resets
    (helper_chat.write_update): the small tracker at most every
    config.SPARK_TRACKER_MINUTES minutes; the four long lists never (0), only
    at a reset. Each copy handed over stays in the chat until the next reset,
    and re-sending the long lists whenever one line changed is what filled
    Spark's chat in an afternoon."""
    import config
    index = store.read("bot_chats/index", {}) if index is None else index
    room = entry.get("room") or ROOM
    # Hand the tracker over again only while something is building. With no
    # session mid-turn in the room it waits (0 = "only at a reset"), so a
    # quiet evening adds nothing to Spark's chat.
    # Prompt: "maybe every half hour that something is building, specifically"
    building = any(session["state"] == "working" for session in in_flight(index, room)["sessions"])
    return [("tracker", "The build, in flight", _tracker_section(index, room),
             config.SPARK_TRACKER_MINUTES if building else 0),
            ("waiting", "Sessions waiting on you", _as_of_reset(_waiting_section(index, room)), 0),
            ("handed_on", "What it handed on lately",
             _as_of_reset(_handed_on_section(conv_id, index)), 0),
            ("build_log", "The live build log", _as_of_reset(_build_log_section()), 0),
            ("projects", "The projects", _as_of_reset(_projects_section()), 0)]


def brief(conv_id, which="all", index=None):
    """This minute's picture, for scripts/spark_brief.py: the tracker, the
    sessions waiting on her with their questions, and what Spark handed on —
    one of them, or all three."""
    index = store.read("bot_chats/index", {}) if index is None else index
    entry = index.get(conv_id) if isinstance(index.get(conv_id), dict) else {}
    room = entry.get("room") or ROOM
    parts = {"flight": lambda: _tracker_section(index, room),
             "waiting": lambda: _waiting_section(index, room),
             "handed": lambda: _handed_on_section(conv_id, index)}
    if which != "all" and which not in parts:
        raise ValueError(f"no such part: {which} (flight, waiting, handed, all)")
    return "\n".join(make() for name, make in parts.items() if which in ("all", name))

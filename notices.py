"""notices.py — everything that is waiting on the owner right now, in one list.

What this is, in plain English: sessions stop and wait for her in five ways.
They ask her questions (scripts/request_input.py), post a plan and wait for
her Go (scripts/plan_ready.py), ask for her sudo password
(sudo_requests.py), ask her to type something into a file (file_edits.py), or
are blocked on a command she has to approve (the ask gate,
tools/act_ask_gate.py). Each of those is already stored state. `waiting()`
reads all five and returns one line per session per thing, oldest first, so
the ear in her room can pop up, chime and read them out, and Spark can see
them too.

`active()` is the other half of what the ear shows: the sessions working now
or lately, one dot each (her roster's dots, kept to title, room and state),
so she can see who is busy without opening the Observatory.

There is no watcher process and no model here: the ear polls this through
`POST /api/ear/notices` (routes/ear.py), and that poll IS the watcher.

Each notice is {key, conv, title, room, kind, about, since, url}:
  key    changes whenever something NEW is asked (a new set of questions, a
         new request), so the ear can tell a notice she's already heard from
         a fresh one. Questions carry no stamp of their own, so their key is
         a short hash of the questions.
  kind   "questions" | "plan" | "sudo" | "file" | "approval"
  url    where clicking it takes her: the session's chat beside its terrain
         (frontend route /observatory/ask).

Touches: the session index (bot_chats/index), sudo_requests.listing,
file_edits.listing, routes/observatory.py (_open_questions,
_pending_approval), swarms.HELPER_ROLES (helpers never wait on her), lanes.py
(which room), routes/ear.py (the door), spark_session.py (its seed),
tests/test_notices.py.

Prompt that produced it: "have some agent maybe in the background watching if
there are things any of them need to say through you. maybe it notifies me
when they are ready for me with questions, and a little popup happens on the
ear, and i can click it at which point it opens an agent session for me in a
new window."
"""
import hashlib
from datetime import datetime, timedelta

import lanes
import store

# How recently a session must have done something to get a dot, and how many
# dots at most. Prompt: "I want the active sessions like the Agent dots to
# maybe show up somewhere on this dashboard as well."
ACTIVE_HOURS = 1
ACTIVE_AT_MOST = 16
KINDS = ("questions", "plan", "sudo", "file", "approval")
# How long an about line may be: one spoken sentence, one card line.
ABOUT_CHARS = 200


def _trim(text):
    text = " ".join(str(text or "").split())
    return text if len(text) <= ABOUT_CHARS else text[:ABOUT_CHARS - 1] + "…"


def _stamp(*parts):
    """A short fingerprint of what was asked, for a key."""
    return hashlib.sha1("\n".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:10]


def url_for(conv_id):
    """Where a notice opens: the session's chat with its terrain beside it."""
    return f"/observatory/ask?conv={conv_id}"


def _open_session(entry, helper_roles):
    return (isinstance(entry, dict) and not entry.get("archived")
            and entry.get("role") not in helper_roles)


def waiting(index=None):
    """Everything waiting on her, oldest first (see the top of the file)."""
    import file_edits
    import sudo_requests
    import swarms
    from routes import observatory
    index = store.read("bot_chats/index", {}) if index is None else index
    index = index if isinstance(index, dict) else {}
    found = []

    def add(conv_id, kind, about, since, stamp):
        entry = index.get(conv_id) if isinstance(index.get(conv_id), dict) else {}
        found.append({"key": f"{conv_id}|{kind}|{stamp}", "conv": conv_id,
                      "title": entry.get("title") or conv_id,
                      "room": lanes.derive_lane(entry), "kind": kind,
                      "about": _trim(about), "since": str(since or ""),
                      "url": url_for(conv_id)})

    # Questions and blocked commands: read off each open session's entry.
    # Same reading as spark_session.waiting_on_her, every room.
    for conv_id, entry in index.items():
        if not _open_session(entry, swarms.HELPER_ROLES):
            continue
        questions = observatory._open_questions(entry)
        if questions:
            about = entry.get("awaiting_about") or questions[0]
            add(conv_id, "questions", about, entry.get("last_at"),
                _stamp(entry.get("awaiting_about") or "", *questions))
        # A plan waiting for her Go (the purple card): keyed on when it was
        # marked, so a plan marked again is new.
        plan = entry.get("plan_ready")
        if isinstance(plan, dict) and plan.get("summary"):
            add(conv_id, "plan", plan["summary"], plan.get("at"), _stamp(plan.get("at"), plan["summary"]))
        try:
            pending = observatory._pending_approval(conv_id)
        except Exception:
            pending = None
        if pending:
            add(conv_id, "approval", pending.get("command"), entry.get("last_at"),
                _stamp(pending.get("command")))

    # Sudo passwords and files to edit: one notice for each session asking.
    # A request a closed session filed still waits on her, so it's kept.
    try:
        for req in sudo_requests.listing()["open"]:
            for asker in req.get("askers") or []:
                if asker.get("conv"):
                    add(asker["conv"], "sudo", req.get("label") or req.get("action"),
                        asker.get("at"), req["id"])
    except Exception:
        pass
    try:
        for req in file_edits.listing()["open"]:
            for asker in req.get("askers") or []:
                if asker.get("conv"):
                    add(asker["conv"], "file", asker.get("reason") or req.get("path"),
                        asker.get("at"), req["id"])
    except Exception:
        pass

    found.sort(key=lambda notice: (notice["since"], notice["conv"], KINDS.index(notice["kind"])))
    return found


def active(index=None, now=None, waiting_list=None):
    """The sessions to draw as dots, waiting ones first, then working, then
    the ones that did something in the last ACTIVE_HOURS: [{conv, title,
    room, state, url}], state "waiting" | "working" | "idle". Helpers and
    closed sessions are left out, as on her roster's front."""
    import swarms
    index = store.read("bot_chats/index", {}) if index is None else index
    index = index if isinstance(index, dict) else {}
    since = ((now or datetime.now()) - timedelta(hours=ACTIVE_HOURS)).isoformat(timespec="seconds")
    waiting_on = {n["conv"] for n in (waiting(index) if waiting_list is None else waiting_list)}
    found = []
    for conv_id, entry in index.items():
        if not _open_session(entry, swarms.HELPER_ROLES):
            continue
        if conv_id in waiting_on:
            state = "waiting"
        elif entry.get("running"):
            state = "working"
        elif str(entry.get("last_at") or "") >= since:
            state = "idle"
        else:
            continue
        found.append({"conv": conv_id, "title": entry.get("title") or conv_id,
                      "room": lanes.derive_lane(entry), "state": state, "url": url_for(conv_id),
                      "last_at": str(entry.get("last_at") or "")})
    # Newest first within each state: sort by time, then (a stable sort) by state.
    order = {"waiting": 0, "working": 1, "idle": 2}
    found.sort(key=lambda dot: dot["last_at"], reverse=True)
    found.sort(key=lambda dot: order[dot["state"]])
    return found[:ACTIVE_AT_MOST]

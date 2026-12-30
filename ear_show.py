"""ear_show.py — what to put on her screen when she asks the ear to show
her something: "pull up my coding sessions", "what projects are being worked
on", "pull up the ear coding mode session".

What this is, in plain English: the ear on her Mac hears a request to show
something (tools/ear/show.py decides that it is one) and sends the words
here through POST /api/ear/show (routes/ear.py). `resolve` turns the words
into a page of the app and one sentence for the ear to say:

  projects      "which projects are being worked on"  -> /terrain/projects,
                and the three busiest projects this week, said aloud
  all sessions  "pull up all my coding sessions"      -> /observatory,
                and how many are working and how many wait on her
  one session   "pull up the ear coding mode session" -> /observatory/ask?conv=<id>
                (its chat beside its terrain). Found by the words of its
                title; failing that, by a project's name, taking the newest
                session filed under that project
  no match      anything else                         -> /observatory,
                saying it couldn't tell which

No model reads the words: it is word overlap with titles and project names,
so it is quick and its mistakes are easy to see. The only thing from her
words that can reach an address is a session id taken from the session
index itself.

A session's project comes from the tags table, which is brought up to date
hourly (projectlink.py), so a session under an hour old is found by its
title only.

Touches: the session index (bot_chats/index), notices.py (who is waiting on
her), projecthistory.py (sessions by project), projectlink.py (the project
names in projects.json), lanes.py (which room), swarms.HELPER_ROLES (helpers
are never shown), routes/observatory.py (whether a session is working),
routes/ear.py (the door), tests/test_ear_show.py.

Prompt that produced it: "I would tell it to pull up the coding session for
whatever project I'm on, or like pull up all of my coding sessions so that I
can review them all, or like what projects are being currently worked on. I
want to be able to understand where that is and then pull it up for me".
"""
import re

import lanes
import store

PROJECTS_URL = "/terrain/projects"
SESSIONS_URL = "/observatory"
# How far back "this week" and "lately" reach, in days.
WEEK_DAYS = 7
PROJECT_SESSION_DAYS = 14
# How many projects the spoken answer names.
PROJECTS_SAID = 3

# Words that say how she asked, not what she wants: stripped before her
# words are matched against titles. "spin" and "plan" are here because many
# session titles open with them ("spin: ear-coding-mode").
COMMAND_WORDS = frozenset("""
    pull bring show open put display up me the my a an all of every for to on in
    coding code session sessions chat chats terrain project projects one that this
    please can could you i so them review see look at is are being worked working
    currently right now which what whatever im i'm hey exo okay ok spin plan
    window screen page with about
""".split())

_NUMBER_WORDS = ("no", "one", "two", "three", "four", "five", "six", "seven",
                 "eight", "nine", "ten", "eleven", "twelve")


def _words(text):
    """Lower-case words, with hyphens, colons and other punctuation read as spaces."""
    return re.findall(r"[a-z0-9]+", str(text or "").lower().replace("'", "").replace("\u2019", ""))


def _count(number, thing):
    """"five sessions", "one session"."""
    said = _NUMBER_WORDS[number] if number < len(_NUMBER_WORDS) else str(number)
    return f"{said} {thing}{'' if number == 1 else 's'}"


def _open_sessions(index):
    """{conv: entry} for every open session she could be shown: not closed,
    not a helper."""
    import swarms
    return {conv: entry for conv, entry in index.items()
            if isinstance(entry, dict) and not entry.get("archived")
            and entry.get("role") not in swarms.HELPER_ROLES}


# --- The three answers ------------------------------------------------------

def _projects_answer():
    """The Projects room, and the busiest projects this week said aloud."""
    import projecthistory
    import projectlink
    names = {project_id: project.get("name") or project_id
             for project_id, project in projectlink.projects().items()}
    counts = {}
    for session in projecthistory.sessions(WEEK_DAYS):
        for project_id in session.get("projects") or []:
            counts[project_id] = counts.get(project_id, 0) + 1
    busiest = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[:PROJECTS_SAID]
    if not busiest:
        say = "No project has had a session this week. Here are the projects."
    else:
        parts = [f"{names.get(busiest[0][0], busiest[0][0])} has {_count(busiest[0][1], 'session')}"]
        parts += [f"{names.get(project_id, project_id)} {_NUMBER_WORDS[n] if n < len(_NUMBER_WORDS) else n}"
                  for project_id, n in busiest[1:]]
        say = "This week: " + ", ".join(parts) + "."
    return {"what": "projects", "url": PROJECTS_URL, "say": say}


def _all_sessions_answer(index, say=None):
    """The Sessions page, with how many are working and how many wait on her."""
    import notices
    from routes import observatory
    sessions = _open_sessions(index)
    working = sum(1 for conv, entry in sessions.items() if observatory._effective_running(conv, entry))
    try:
        waiting = len({notice["conv"] for notice in notices.waiting(index) if notice["conv"] in sessions})
    except Exception:
        waiting = 0
    are = lambda n: "is" if n == 1 else "are"
    counts = (f"{_NUMBER_WORDS[working] if working < len(_NUMBER_WORDS) else working} {are(working)} working, "
              f"{_NUMBER_WORDS[waiting] if waiting < len(_NUMBER_WORDS) else waiting} {are(waiting)} waiting on you.")
    counts = counts[0].upper() + counts[1:]
    return {"what": "sessions", "url": SESSIONS_URL,
            "say": f"{say or 'Opening all your sessions.'} {counts}"}


def _session_answer(conv, entry, others=0):
    """One session's chat beside its terrain."""
    say = f"Opening {entry.get('title') or 'that session'}."
    if others:
        say += f" It has {_count(others, 'other')}; say 'pull up all my sessions' to see them."
    return {"what": "session", "conv": conv, "url": f"/observatory/ask?conv={conv}", "say": say}


# --- Finding the one she means ----------------------------------------------

def _by_title(wanted, sessions):
    """The open session whose title shares the most of her words. Ties go
    to a Coding-room session, then to the newest."""
    best = None
    for conv, entry in sessions.items():
        overlap = len(wanted & set(_words(entry.get("title"))))
        if not overlap:
            continue
        rank = (overlap, lanes.derive_lane(entry) == "coding", str(entry.get("last_at") or ""))
        if best is None or rank > best[0]:
            best = (rank, conv)
    return best[1] if best else None


def _by_project(wanted, index):
    """(the project's name, the newest session filed under it, how many
    others) for a project her words name; None when they name none. The
    session is None when nothing has worked in that project lately."""
    import projecthistory
    import projectlink
    for project_id, project in projectlink.projects().items():
        name = project.get("name") or project_id
        if not (wanted & ({project_id.lower()} | set(_words(name)))):
            continue
        recent = [session["id"] for session in projecthistory.sessions(PROJECT_SESSION_DAYS, project_id)
                  if isinstance(index.get(session["id"]), dict)]
        live = [conv for conv in recent if not index[conv].get("archived")]
        chosen = (live or recent or [None])[0]
        return name, chosen, max(0, len(recent) - 1)
    return None


def resolve(text, index=None):
    """Her words -> {what, url, say} (and `conv` for one session). See the
    top of the file for the four answers."""
    index = store.read("bot_chats/index", {}) if index is None else index
    index = index if isinstance(index, dict) else {}
    said = _words(text)
    words = set(said)
    wanted = {word for word in said if word not in COMMAND_WORDS and len(word) > 1}

    # Which projects: the word "projects" with nothing more particular named.
    if "projects" in words and not wanted:
        return _projects_answer()
    # Every session: "all"/"every" with sessions, or "my sessions" alone.
    if words & {"sessions", "chats"} and (words & {"all", "every"} or not wanted):
        return _all_sessions_answer(index)

    sessions = _open_sessions(index)
    if wanted:
        conv = _by_title(wanted, sessions)
        if conv:
            return _session_answer(conv, sessions[conv])
        found = _by_project(wanted, index)
        if found:
            name, conv, others = found
            if conv:
                return _session_answer(conv, index[conv], others)
            return {"what": "projects", "url": PROJECTS_URL,
                    "say": f"Nothing has worked on {name} in two weeks, so here are the projects."}
    if "projects" in words:
        return _projects_answer()
    return _all_sessions_answer(index, say="I couldn't tell which session, so here are all of them.")

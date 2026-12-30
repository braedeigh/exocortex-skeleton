"""What was built when, by project — the numbers behind the Projects room.

**What this is, in plain English.** exo.db holds every git commit with the
files it changed, and every agent session with the files it touched;
projectlink.py says which project a file is in. This module puts them
together into the answers the Projects room (/terrain/projects) and
scripts/project_history.py both show:

  - `overview`: each project with its size, and a month-by-month count of the
    commits that changed its files and the sessions that worked in it;
  - `project`: one project close up — its files changed most, its latest
    sessions, its live build-log items;
  - `together`: the files that change in the same commits as one file, each
    with its own project — where two projects are tangled, it shows here;
  - `sessions`: recent sessions with the project each worked in.

It only reads. A session's project comes from the tags table, which
scripts/backfill_tags.py brings up to date every hour, so a session younger
than an hour may not be filed yet.

Touches: projectlink.py (file -> project, and the tags it reads), the
`commits`, `commit_files`, `files`, `file_paths` and `sessions` tables
(sqlstore.py), buildlog.py (the live items), routes/project_history.py and
scripts/project_history.py (the two callers), tests/test_project_history.py.

Prompt: "I am interested in seeing which parts of the exocortex are built over
time and which files are associated with which files and broadly what the
title of the project they're acting in is." — then, asked how to see it: "A page."
"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta

import buildlog
import projectlink
import sqlstore

REPO = projectlink.REPO
# How many of each list one project's close-up carries.
TOP_FILES = 12
LATEST_SESSIONS = 12


def _project_commits(conn, project_for):
    """Every commit in the app's repo with what it did to each project:
    {sha: (day, {project: files changed})}."""
    found = {}
    for sha, authored_at, path in conn.execute(
            "SELECT c.sha, c.authored_at, f.path FROM commits c"
            " JOIN commit_files cf ON cf.sha = c.sha JOIN files f ON f.id = cf.file_id"
            " WHERE c.repo = ? AND f.repo = ?", (REPO, REPO)):
        project_id = project_for(path)
        if project_id:
            found.setdefault(sha, (str(authored_at)[:10], Counter()))[1][project_id] += 1
    return found


def _session_rows(conn):
    """Every session with a time on it: (id, title, room, when last active)."""
    return [(session_id, title or "", lane or "", str(last_at or started))
            for session_id, title, lane, started, last_at in conn.execute(
                "SELECT id, title, lane, started, last_at FROM sessions"
                " WHERE COALESCE(last_at, started) IS NOT NULL")]


def overview():
    """Every project with its totals, and the months work happened in.

    {"projects": [{id, name, what, commits, sessions, live_items, first, latest}],
     "months": ["2026-07", …],
     "timeline": {project: {month: {"commits": n, "sessions": n}}}}
    A commit counts once for each project whose files it changed; a session
    once for each project it is filed under."""
    known = projectlink.projects()
    project_for = projectlink.resolver(known)
    conn = sqlstore.open_db()
    try:
        commits = _project_commits(conn, project_for)
        filed = projectlink.tagged("session", conn)
        sessions = _session_rows(conn)
        items = projectlink.tagged("build", conn)
    finally:
        conn.close()
    timeline = {project_id: defaultdict(lambda: {"commits": 0, "sessions": 0})
                for project_id in known}
    days = defaultdict(list)
    for day, touched in commits.values():
        for project_id in touched:
            timeline[project_id][day[:7]]["commits"] += 1
            days[project_id].append(day)
    session_count = Counter()
    for session_id, _, _, when in sessions:
        for project_id in filed.get(session_id, []):
            if project_id in timeline:
                timeline[project_id][when[:7]]["sessions"] += 1
                session_count[project_id] += 1
    live = {str(item["id"]) for item in buildlog.items()}
    live_count = Counter(project_id for item_id, where in items.items() if item_id in live
                         for project_id in where)
    months = sorted({month for by_month in timeline.values() for month in by_month})
    return {
        "projects": [{"id": project_id, "name": project.get("name") or project_id,
                      "what": project.get("what") or "",
                      "commits": len(days[project_id]), "sessions": session_count[project_id],
                      "live_items": live_count[project_id],
                      "first": min(days[project_id], default=None),
                      "latest": max(days[project_id], default=None)}
                     for project_id, project in known.items()],
        "months": months,
        "timeline": {project_id: dict(by_month) for project_id, by_month in timeline.items()},
    }


def project(project_id):
    """One project close up, or None when there is no such project:
    {id, name, what, files: [{path, commits}], sessions: [{id, title, room,
    last_at, also}], items: [{id, status, title, raised_on}]}. `also` is the
    other project a session is filed under, when it has two."""
    known = projectlink.projects()
    if project_id not in known:
        return None
    project_for = projectlink.resolver(known)
    conn = sqlstore.open_db()
    try:
        changed = Counter()
        for (path,) in conn.execute(
                "SELECT f.path FROM commit_files cf JOIN files f ON f.id = cf.file_id"
                " JOIN commits c ON c.sha = cf.sha WHERE c.repo = ? AND f.repo = ?"
                " AND f.deleted_at IS NULL", (REPO, REPO)):
            if project_for(path) == project_id:
                changed[path] += 1
        filed = projectlink.tagged("session", conn)
        sessions = sorted((row for row in _session_rows(conn) if project_id in filed.get(row[0], [])),
                          key=lambda row: row[3], reverse=True)
        items = projectlink.tagged("build", conn)
    finally:
        conn.close()
    return {
        "id": project_id, "name": known[project_id].get("name") or project_id,
        "what": known[project_id].get("what") or "",
        "files": [{"path": path, "commits": count} for path, count in changed.most_common(TOP_FILES)],
        "sessions": [{"id": session_id, "title": title, "room": room, "last_at": when,
                      "also": [other for other in filed[session_id] if other != project_id]}
                     for session_id, title, room, when in sessions[:LATEST_SESSIONS]],
        "session_count": len(sessions),
        "items": [{"id": item["id"], "status": item["status"], "title": item["title"],
                   "raised_on": item["raised_on"]}
                  for item in buildlog.items() if project_id in items.get(str(item["id"]), [])],
    }


def together(path, top=15):
    """The files most often changed in the same commit as one file, or None
    when git has never seen that path in the app's repo:
    {path, project, commits, with: [{path, project, shared}]}."""
    project_for = projectlink.resolver()
    conn = sqlstore.open_db()
    try:
        found = conn.execute("SELECT file_id FROM file_paths WHERE repo = ? AND path = ?",
                             (REPO, path)).fetchone()
        if found is None:
            return None
        own = conn.execute("SELECT COUNT(*) FROM commit_files WHERE file_id = ?",
                           (found[0],)).fetchone()[0]
        rows = conn.execute(
            "SELECT f.path, COUNT(*) AS shared FROM commit_files mine"
            " JOIN commit_files theirs ON theirs.sha = mine.sha AND theirs.file_id != mine.file_id"
            " JOIN files f ON f.id = theirs.file_id"
            " WHERE mine.file_id = ? AND f.repo = ? AND f.deleted_at IS NULL"
            " GROUP BY f.id ORDER BY shared DESC, f.path LIMIT ?",
            (found[0], REPO, int(top))).fetchall()
    finally:
        conn.close()
    return {"path": path, "project": project_for(path), "commits": own,
            "with": [{"path": other, "project": project_for(other), "shared": shared}
                     for other, shared in rows]}


def sessions(days=14, project_id=None):
    """The sessions active in the last `days` days, newest first, each with
    the projects it is filed under: [{id, title, room, last_at, projects}].
    `project_id` keeps one project's; the word "none" keeps the unfiled ones."""
    since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    conn = sqlstore.open_db()
    try:
        filed = projectlink.tagged("session", conn)
        rows = [row for row in _session_rows(conn) if row[3] >= since]
    finally:
        conn.close()
    found = []
    for session_id, title, room, when in sorted(rows, key=lambda row: row[3], reverse=True):
        where = filed.get(session_id, [])
        if project_id == "none" and where:
            continue
        if project_id not in (None, "none") and project_id not in where:
            continue
        found.append({"id": session_id, "title": title, "room": room, "last_at": when,
                      "projects": where})
    return found

#!/usr/bin/env python3
"""project_history.py — what was built when, by project, read from the record.

**What this does, in plain English.** The app's code is cut into projects
(projects.json), and exo.db already holds every git commit with the files it
changed, and every agent session with the files it touched. Put together
(projectlink.py says which project a file is in), they answer four questions:

    project_history.py timeline [--months 6]
        Month by month, how much work went into each project: the commits
        that changed its files, and the sessions that worked in it.

    project_history.py sessions [--project journal] [--days 14]
        The sessions of the last N days with the project each worked in,
        newest first. `--project none` lists the ones no project claims.

    project_history.py together <path> [--top 15]
        The files that change together with one file: how many commits
        changed both, and which project each of those files is in. A file
        that keeps changing alongside files in another project is where two
        projects are tangled.

    project_history.py project <id>
        One project at a glance: its first and latest commit, how many
        commits and sessions, the files changed most, and its live build items.

It only reads. A session's project comes from the tags table, which
scripts/backfill_tags.py brings up to date every hour, so a session younger
than an hour may not be filed yet.

Touches: projectlink.py (file -> project; the tags it reads), the `commits`,
`commit_files`, `files`, `sessions` and `tags` tables (sqlstore.py),
buildlog.py (the live items), tests/test_projectlink.py.

Prompt: "I am interested in seeing which parts of the exocortex are built over
time and which files are associated with which files and broadly what the
title of the project they're acting in is."
"""
import argparse
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import buildlog      # noqa: E402
import projectlink   # noqa: E402
import sqlstore      # noqa: E402


def _commit_projects(conn):
    """{commit: (month, {projects whose files it changed})} for the app's repo."""
    project_for = projectlink.resolver()
    found = {}
    for sha, authored_at, path in conn.execute(
            "SELECT c.sha, c.authored_at, f.path FROM commits c"
            " JOIN commit_files cf ON cf.sha = c.sha JOIN files f ON f.id = cf.file_id"
            " WHERE c.repo = ? AND f.repo = ?", (projectlink.REPO, projectlink.REPO)):
        month, touched = found.setdefault(sha, (str(authored_at)[:7], set()))
        project_id = project_for(path)
        if project_id:
            touched.add(project_id)
    return found


def timeline(args):
    """Print, for each of the last N months, each project's commits and sessions."""
    conn = sqlstore.open_db()
    try:
        commits = defaultdict(Counter)
        for month, touched in _commit_projects(conn).values():
            for project_id in touched:
                commits[month][project_id] += 1
        filed = projectlink.tagged("session", conn)
        sessions = defaultdict(Counter)
        for session_id, started in conn.execute("SELECT id, started FROM sessions"):
            for project_id in filed.get(session_id, []):
                sessions[str(started or session_id)[:7]][project_id] += 1
    finally:
        conn.close()
    months = sorted(set(commits) | set(sessions))[-args.months:]
    names = list(projectlink.projects())
    print("commits that changed a project's files / sessions that worked in it\n")
    print(f"{'':<9}" + "".join(f"{name[:11]:>12}" for name in names))
    for month in months:
        cells = [f"{commits[month][name]}/{sessions[month][name]}"
                 if commits[month][name] or sessions[month][name] else "." for name in names]
        print(f"{month:<9}" + "".join(f"{cell:>12}" for cell in cells))


def sessions(args):
    """Print the recent sessions with the project each worked in."""
    since = (datetime.now() - timedelta(days=args.days)).isoformat(timespec="seconds")
    conn = sqlstore.open_db()
    try:
        filed = projectlink.tagged("session", conn)
        # Newest first by when it was last active; a row with no time at all
        # (a test or import leftover) is left out.
        rows = conn.execute("SELECT id, title, lane, started FROM sessions"
                            " WHERE COALESCE(last_at, started) >= ?"
                            " ORDER BY COALESCE(last_at, started) DESC", (since,)).fetchall()
    finally:
        conn.close()
    shown = 0
    for session_id, title, lane, started in rows:
        where = filed.get(session_id, [])
        if args.project == "none" and where:
            continue
        if args.project not in (None, "none") and args.project not in where:
            continue
        print(f"{session_id}  [{', '.join(where) or 'no project'}]  {title or ''}  ({lane or '?'})")
        shown += 1
    print(f"-- {shown} session(s) in the last {args.days} days", file=sys.stderr)


def together(args):
    """Print the files most often changed in the same commit as one file."""
    conn = sqlstore.open_db()
    try:
        found = conn.execute(
            "SELECT file_id FROM file_paths WHERE repo = ? AND path = ?",
            (projectlink.REPO, args.path)).fetchone()
        if found is None:
            raise ValueError(f"git has never seen {args.path} in the app's repo")
        own = conn.execute("SELECT COUNT(*) FROM commit_files WHERE file_id = ?",
                           (found[0],)).fetchone()[0]
        rows = conn.execute(
            "SELECT f.path, COUNT(*) AS shared FROM commit_files mine"
            " JOIN commit_files theirs ON theirs.sha = mine.sha AND theirs.file_id != mine.file_id"
            " JOIN files f ON f.id = theirs.file_id"
            " WHERE mine.file_id = ? AND f.repo = ? AND f.deleted_at IS NULL"
            " GROUP BY f.id ORDER BY shared DESC, f.path LIMIT ?",
            (found[0], projectlink.REPO, args.top)).fetchall()
    finally:
        conn.close()
    project_for = projectlink.resolver()
    print(f"{args.path} [{project_for(args.path) or 'no project'}] — changed in {own} commit(s)."
          " Changed in the same commit:\n")
    for path, shared in rows:
        print(f"{shared:>4} of {own}  [{project_for(path) or 'no project'}]  {path}")


def project(args):
    """Print one project at a glance."""
    known = projectlink.projects()
    if args.id not in known:
        raise ValueError(f"no such project: {args.id} (the projects are: {', '.join(known)})")
    project_for = projectlink.resolver(known)
    conn = sqlstore.open_db()
    try:
        changed, days = Counter(), []
        seen = set()
        for sha, authored_at, path in conn.execute(
                "SELECT c.sha, c.authored_at, f.path FROM commits c"
                " JOIN commit_files cf ON cf.sha = c.sha JOIN files f ON f.id = cf.file_id"
                " WHERE c.repo = ? AND f.repo = ?", (projectlink.REPO, projectlink.REPO)):
            if project_for(path) == args.id:
                changed[path] += 1
                if sha not in seen:
                    seen.add(sha)
                    days.append(str(authored_at)[:10])
        worked = [s for s, filed in projectlink.tagged("session", conn).items() if args.id in filed]
        filed_items = projectlink.tagged("build", conn)
    finally:
        conn.close()
    print(f"{args.id} — {known[args.id].get('name')}: {known[args.id].get('what')}\n")
    if days:
        print(f"{len(seen)} commit(s), first {min(days)}, latest {max(days)};"
              f" {len(worked)} session(s) worked in it.")
    else:
        print(f"no commits yet; {len(worked)} session(s) worked in it.")
    print("\nFiles changed most:")
    for path, count in changed.most_common(10):
        print(f"{count:>5}  {path}")
    live = [item for item in buildlog.items() if args.id in filed_items.get(str(item["id"]), [])]
    print(f"\nLive build items ({len(live)}):")
    for item in live:
        print(f"  #{item['id']} [{item['status']}] {item['title']}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="What was built when, by project.")
    commands = parser.add_subparsers(dest="command", required=True)
    timing = commands.add_parser("timeline", help="month by month, work per project")
    timing.add_argument("--months", type=int, default=6)
    timing.set_defaults(run=timeline)
    listing = commands.add_parser("sessions", help="recent sessions with their project")
    listing.add_argument("--project")
    listing.add_argument("--days", type=int, default=14)
    listing.set_defaults(run=sessions)
    pairing = commands.add_parser("together", help="the files that change with one file")
    pairing.add_argument("path")
    pairing.add_argument("--top", type=int, default=15)
    pairing.set_defaults(run=together)
    one = commands.add_parser("project", help="one project at a glance")
    one.add_argument("id")
    one.set_defaults(run=project)
    args = parser.parse_args(argv)
    # A bad value is refused with its reason and exit 2, like the other doors.
    try:
        args.run(args)
    except ValueError as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    # Put this run on the runtime map (runtime_sensor.py), same as the other
    # standalone scripts.
    import runtime_sensor
    runtime_sensor.attach()
    sys.exit(main())

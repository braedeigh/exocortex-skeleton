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

The numbers are worked out in projecthistory.py, which the Projects room
(/terrain/projects) reads too; this script only prints them.

Touches: projecthistory.py (the numbers), tests/test_project_history.py.

Prompt: "I am interested in seeing which parts of the exocortex are built over
time and which files are associated with which files and broadly what the
title of the project they're acting in is."
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import projecthistory   # noqa: E402


def timeline(args):
    """Print, for each of the last N months, each project's commits and sessions."""
    found = projecthistory.overview()
    names = [project["id"] for project in found["projects"]]
    print("commits that changed a project's files / sessions that worked in it\n")
    print(f"{'':<9}" + "".join(f"{name[:11]:>12}" for name in names))
    for month in found["months"][-args.months:]:
        cells = []
        for name in names:
            cell = found["timeline"][name].get(month) or {"commits": 0, "sessions": 0}
            cells.append(f"{cell['commits']}/{cell['sessions']}"
                         if cell["commits"] or cell["sessions"] else ".")
        print(f"{month:<9}" + "".join(f"{cell:>12}" for cell in cells))


def sessions(args):
    """Print the recent sessions with the project each worked in."""
    found = projecthistory.sessions(args.days, args.project)
    for session in found:
        print(f"{session['id']}  [{', '.join(session['projects']) or 'no project'}]"
              f"  {session['title']}  ({session['room'] or '?'})")
    print(f"-- {len(found)} session(s) in the last {args.days} days", file=sys.stderr)


def together(args):
    """Print the files most often changed in the same commit as one file."""
    found = projecthistory.together(args.path, args.top)
    if found is None:
        raise ValueError(f"git has never seen {args.path} in the app's repo")
    print(f"{found['path']} [{found['project'] or 'no project'}] — changed in"
          f" {found['commits']} commit(s). Changed in the same commit:\n")
    for other in found["with"]:
        print(f"{other['shared']:>4} of {found['commits']}"
              f"  [{other['project'] or 'no project'}]  {other['path']}")


def project(args):
    """Print one project at a glance."""
    found = projecthistory.project(args.id)
    if found is None:
        raise ValueError(f"no such project: {args.id}")
    totals = next(p for p in projecthistory.overview()["projects"] if p["id"] == args.id)
    print(f"{found['id']} — {found['name']}: {found['what']}\n")
    if totals["first"]:
        print(f"{totals['commits']} commit(s), first {totals['first']}, latest {totals['latest']};"
              f" {found['session_count']} session(s) worked in it.")
    else:
        print(f"no commits yet; {found['session_count']} session(s) worked in it.")
    print("\nFiles changed most:")
    for changed in found["files"]:
        print(f"{changed['commits']:>5}  {changed['path']}")
    print(f"\nLive build items ({len(found['items'])}):")
    for item in found["items"]:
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

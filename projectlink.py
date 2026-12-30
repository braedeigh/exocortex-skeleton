"""Which project a file, a session and a build-log item belong to.

**What this is, in plain English.** `projects.json` cuts the app's code into
projects (journal, kitchen, workshop, …) by listing each project's files. This
module turns that list into answers about work:

  - a FILE's project is looked up in the list (`project_of`);
  - a SESSION's project is the project of the files it edited
    (`session_projects`): count the files it wrote per project, and keep each
    project that holds at least SHARE of them (at most MOST). A session that
    edited nothing is judged by the files it read instead. No model reads its
    words: which files a session touched is a recorded fact (`session_files`),
    and it was measured before this was built — files alone gave one clear
    project for 291 of the 380 past sessions that edited app code;
  - a BUILD-LOG ITEM's project is set by hand (`assign`), by whoever files
    it or reads it. It is NOT looked up: that was tried first, from the
    sessions and commits an item's notes name, and it filed about one live
    item in five under the wrong project (an idea for one project is often
    raised by a session working on another). For an item, the words say
    what it is about; the files don't.

The answers are kept as rows in the universal `tags` table, namespace
`project` (docs/tags-architecture.md): `file:skeleton/<path>`,
`session:<id>`, `build:<id>`. The looked-up rows (files, sessions) are
`derived` and are rebuilt every hour by scripts/backfill_tags.py
(`derived_rows`), which also takes away the ones that no longer hold — a
session's project can change as it works. A hand assignment is `manual` when
the owner made it and `cricket` when an agent did.

Touches: projects.json (the list), the `files`, `session_files` and `tags`
tables (sqlstore.py),
scripts/backfill_tags.py (writes the derived rows), scripts/build_log.py (the
hand assignment), scripts/project_history.py and spark_session.py (readers),
tests/test_projectlink.py.

Prompt that produced this: "making it create threads that are projects and
stuff and linking to-do items to projects" — then, on how a session gets its
project: "I want the most efficient way to sort agent sessions by project …
I am interested in seeing which parts of the exocortex are built over time
and which files are associated with which files and broadly what the title of
the project they're acting in is."
"""
import json
import re
from collections import Counter
from pathlib import Path

import sqlstore
import store

NAMESPACE = "project"
# The repo projects.json describes, as the `files` table names it.
REPO = "skeleton"
# A session is filed under each project holding at least this share
# of its files, and under at most this many.
SHARE = 0.3
MOST = 2
# A session that edited nothing is judged by what it read, once it has read
# at least this many files that belong to a project.
MIN_READS = 3



def projects():
    """The projects, as projects.json has them: {id: {name, what, modules, …}}."""
    try:
        found = json.loads((Path(store.BUILD_DIR) / "projects.json")
                           .read_text(encoding="utf-8")).get("projects", {})
    except (OSError, ValueError):
        return {}
    return {project_id: project for project_id, project in found.items()
            if isinstance(project, dict)}


def _lookup(found):
    """The projects list turned around: exact paths, and folder prefixes."""
    exact, prefixes = {}, []
    for project_id, project in found.items():
        for name in project.get("modules") or []:
            exact[name] = project_id
        for name in project.get("scripts") or []:
            exact[f"scripts/{name}"] = project_id
        for name in project.get("routes") or []:
            # A route is one file, or a folder of them (routes/kitchen/).
            exact[f"routes/{name}"] = project_id
            if not name.endswith(".py"):
                prefixes.append((f"routes/{name}/", project_id))
        for name in project.get("frontend") or []:
            prefixes.append((f"frontend/src/features/{name}/", project_id))
            exact[f"frontend/src/routes/{name}.tsx"] = project_id
        for name in project.get("tools") or []:
            exact[f"tools/{name}"] = project_id
            if not name.endswith(".py"):
                prefixes.append((f"tools/{name}/", project_id))
    return exact, prefixes


def resolver(found=None):
    """A function path -> project id or None, for paths inside the app's repo.

    A file the list names is its project's. A test file is filed with the
    code it tests, found by its name: tests/test_buildlog.py with buildlog.py,
    tests/test_todos_routes.py with routes/todos.py. Anything else — shared
    frontend shell, docs, config — belongs to no project, and says so."""
    exact, prefixes = _lookup(projects() if found is None else found)

    def project_of(path):
        path = str(path or "")
        if path in exact:
            return exact[path]
        for prefix, project_id in prefixes:
            if path.startswith(prefix):
                return project_id
        tested = re.match(r"^tests/test_(\w+)\.py$", path)
        if tested:
            stem = tested.group(1)
            for guess in (f"{stem}.py", f"routes/{stem}.py", f"scripts/{stem}.py",
                          f"routes/{stem.removesuffix('_routes')}.py",
                          f"{stem.removesuffix('_cli')}.py"):
                if guess in exact:
                    return exact[guess]
        return None

    return project_of


def project_of(path):
    """The project one path in the app's repo belongs to, or None."""
    return resolver()(path)


def _pick(counts):
    """The projects a pile of files points at: each holding at least SHARE of
    the files that belong to any project, biggest first, at most MOST."""
    total = sum(counts.values())
    if not total:
        return []
    kept = [(project_id, n) for project_id, n in counts.most_common() if n / total >= SHARE]
    return [project_id for project_id, _ in kept[:MOST]]


def session_counts(conn, found=None):
    """{session: (files written per project, files read per project)}, counting
    each file once however many times it was touched."""
    project_for = resolver(found)
    counts = {}
    for session_id, path, wrote, read in conn.execute(
            "SELECT sf.session_id, f.path, sf.writes + sf.creates, sf.reads"
            " FROM session_files sf JOIN files f ON f.id = sf.file_id WHERE f.repo = ?", (REPO,)):
        project_id = project_for(path)
        if project_id is None:
            continue
        written, was_read = counts.setdefault(session_id, (Counter(), Counter()))
        if wrote:
            written[project_id] += 1
        elif read:
            was_read[project_id] += 1
    return counts


def session_projects(conn, found=None):
    """{session: [project ids]} for every session the files place: by the
    files it edited, or — having edited none — by the files it read."""
    placed = {}
    for session_id, (written, was_read) in session_counts(conn, found).items():
        if written:
            picked = _pick(written)
        elif sum(was_read.values()) >= MIN_READS:
            picked = _pick(was_read)
        else:
            picked = []
        if picked:
            placed[session_id] = picked
    return placed


def _hand_assigned(conn):
    """The subjects a person or an agent gave a project by hand."""
    return {subject for (subject,) in conn.execute(
        "SELECT DISTINCT subject FROM tags WHERE ns = ? AND source != 'derived'", (NAMESPACE,))}


def derived_rows(conn):
    """Every looked-up (subject, project) pair as it stands now: each file in
    the app's repo that belongs to a project, and each session the files
    place. A subject that was given a project by hand is left out: the hand
    wins."""
    found = projects()
    project_for = resolver(found)
    rows = set()
    for (path,) in conn.execute(
            "SELECT path FROM files WHERE repo = ? AND deleted_at IS NULL", (REPO,)):
        project_id = project_for(path)
        if project_id:
            rows.add((f"file:{REPO}/{path}", project_id))
    for session_id, picked in session_projects(conn, found).items():
        rows |= {(f"session:{session_id}", project_id) for project_id in picked}
    by_hand = _hand_assigned(conn)
    return {(subject, project_id) for subject, project_id in rows if subject not in by_hand}


def refresh(conn):
    """Bring the derived project rows up to now, inside the caller's
    transaction: add the pairs that hold, and take away the derived ones that
    no longer do. Returns (added, removed)."""
    wanted = derived_rows(conn)
    have = {(subject, tag) for subject, tag in conn.execute(
        "SELECT subject, tag FROM tags WHERE ns = ? AND source = 'derived'", (NAMESPACE,))}
    for subject, project_id in wanted - have:
        conn.execute("INSERT OR IGNORE INTO tags (subject, ns, tag, source)"
                     " VALUES (?, ?, ?, 'derived')", (subject, NAMESPACE, project_id))
    for subject, project_id in have - wanted:
        conn.execute("DELETE FROM tags WHERE subject = ? AND ns = ? AND tag = ?"
                     " AND source = 'derived'", (subject, NAMESPACE, project_id))
    return len(wanted - have), len(have - wanted)


def assign(subject, project_ids, by_owner=False):
    """Give one subject its projects by hand, replacing whatever it had.
    `manual` when the owner made the choice, `cricket` when an agent did.
    Raises ValueError for a project that isn't in projects.json."""
    known = projects()
    unknown = [project_id for project_id in project_ids if project_id not in known]
    if unknown:
        raise ValueError(f"no such project: {', '.join(unknown)} (the projects are:"
                         f" {', '.join(known)})")
    conn = sqlstore.open_db()
    try:
        sqlstore.begin_immediate(conn)
        try:
            conn.execute("DELETE FROM tags WHERE subject = ? AND ns = ?", (subject, NAMESPACE))
            for project_id in project_ids:
                conn.execute("INSERT INTO tags (subject, ns, tag, source) VALUES (?, ?, ?, ?)",
                             (subject, NAMESPACE, project_id, "manual" if by_owner else "cricket"))
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    return list(project_ids)


def tagged(family, conn=None):
    """{local id: [project ids]} for every subject of one family ("build",
    "session", "file") that has a project, read from the tags table."""
    own = conn is None
    conn = sqlstore.open_db() if own else conn
    try:
        found = {}
        for subject, project_id in conn.execute(
                "SELECT subject, tag FROM tags WHERE ns = ? AND subject LIKE ? ORDER BY tag",
                (NAMESPACE, family + ":%")):
            found.setdefault(subject.split(":", 1)[1], []).append(project_id)
        return found
    finally:
        if own:
            conn.close()

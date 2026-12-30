"""Which project a file, a session and a build-log item belong to
(projectlink.py), the way it is really used.

What these pin: every file projects.json names resolves to its own project,
and a test file is filed with the code it tests; a session is filed by the
files it edited, by the files it read when it edited none, and under no
project when the files don't say; the hourly refresh adds what holds, takes
away what stopped holding, and never touches a project given by hand; a
build-log item is filed only by hand, through the build log's own door, and
the list can be read one project at a time.
"""
import importlib.util
import json
from pathlib import Path

import pytest

import buildlog
import projectlink
import sqlstore
import store

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "build_log.py"


def _build_log(capsys, *argv):
    spec = importlib.util.spec_from_file_location("build_log_cli", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    code = module.main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _touch(session, *touches):
    """A session touched these files: (path, writes, reads) each."""
    conn = sqlstore.open_db()
    try:
        conn.execute("INSERT OR IGNORE INTO sessions (id, title) VALUES (?, ?)", (session, session))
        for path, writes, reads in touches:
            found = conn.execute("SELECT id FROM files WHERE repo = 'skeleton' AND path = ?",
                                 (path,)).fetchone()
            file_id = found[0] if found else conn.execute(
                "INSERT INTO files (repo, path) VALUES ('skeleton', ?)", (path,)).lastrowid
            conn.execute("INSERT OR REPLACE INTO session_files (session_id, file_id, writes, reads)"
                         " VALUES (?, ?, ?, ?)", (session, file_id, writes, reads))
        conn.commit()
    finally:
        conn.close()


def _refresh():
    conn = sqlstore.open_db()
    try:
        sqlstore.begin_immediate(conn)
        result = projectlink.refresh(conn)
        conn.execute("COMMIT")
        return result
    finally:
        conn.close()


def test_every_file_the_projects_list_names_resolves_to_its_own_project():
    found = projectlink.projects()
    project_for = projectlink.resolver(found)
    assert len(found) >= 10
    for project_id, project in found.items():
        for name in project.get("modules") or []:
            assert project_for(name) == project_id
        for name in project.get("scripts") or []:
            assert project_for(f"scripts/{name}") == project_id
        for name in project.get("routes") or []:
            path = f"routes/{name}" if name.endswith(".py") else f"routes/{name}/anything.py"
            assert project_for(path) == project_id
        for name in project.get("frontend") or []:
            assert project_for(f"frontend/src/features/{name}/Page.tsx") == project_id


def test_a_test_file_is_filed_with_the_code_it_tests_and_shared_files_with_nothing():
    project_for = projectlink.resolver()
    assert project_for("tests/test_buildlog.py") == project_for("buildlog.py") is not None
    assert project_for("tests/test_todos_routes.py") == project_for("routes/todos.py") is not None
    for shared in ("CLAUDE.md", "docs/swarms.md", "frontend/src/shell/tabs.ts",
                   "tests/test_nothing_by_this_name.py", ""):
        assert project_for(shared) is None


def test_a_session_is_filed_by_the_files_it_edited(data_dir):
    journal, kitchen = "routes/cards.py", "routes/food.py"
    project_for = projectlink.resolver()
    # Mostly journal, one kitchen file among five, and a lot of reading elsewhere.
    _touch("mostly-journal", ("routes/cards.py", 3, 0), ("routes/threads.py", 1, 0),
           ("routes/person.py", 1, 0), ("routes/pond.py", 2, 0), (kitchen, 1, 0),
           ("routes/money.py", 0, 9), ("CLAUDE.md", 4, 0))
    # Half and half: both.
    _touch("two-projects", (journal, 1, 0), (kitchen, 1, 0))
    # Edited nothing, read enough of one project: filed by its reading.
    _touch("planner", ("routes/food.py", 0, 2), ("routes/nutrition.py", 0, 1),
           ("routes/recipe_nutrition.py", 0, 1))
    # Edited nothing and read too little, or only shared files: not filed.
    _touch("glance", (kitchen, 0, 1))
    _touch("docs-only", ("CLAUDE.md", 2, 0), ("docs/swarms.md", 1, 0))

    conn = sqlstore.open_db()
    try:
        placed = projectlink.session_projects(conn)
    finally:
        conn.close()

    assert placed["mostly-journal"] == [project_for(journal)]
    assert set(placed["two-projects"]) == {project_for(journal), project_for(kitchen)}
    assert placed["planner"] == [project_for(kitchen)]
    assert "glance" not in placed and "docs-only" not in placed


def test_the_refresh_follows_a_session_as_its_work_moves_and_leaves_a_hand_alone(data_dir):
    project_for = projectlink.resolver()
    journal, kitchen = project_for("routes/cards.py"), project_for("routes/food.py")
    _touch("mover", ("routes/cards.py", 1, 0))
    _touch("pinned", ("routes/cards.py", 1, 0))
    _refresh()
    assert projectlink.tagged("session")["mover"] == [journal]
    assert projectlink.tagged("file")["skeleton/routes/cards.py"] == [journal]

    # She says where one belongs; the other goes on to do far more kitchen work.
    projectlink.assign("session:pinned", ["money"], by_owner=True)
    for path in ("routes/food.py", "routes/nutrition.py", "routes/recipe_nutrition.py",
                 "routes/recipe_share.py"):
        _touch("mover", (path, 1, 0))
        _touch("pinned", (path, 1, 0))
    _refresh()

    filed = projectlink.tagged("session")
    assert filed["mover"] == [kitchen]          # journal fell under the share and was taken away
    assert filed["pinned"] == ["money"]         # her hand wins over the files
    # Running it again changes nothing.
    assert _refresh() == (0, 0)


def test_a_build_item_is_filed_by_hand_and_the_list_reads_one_project_at_a_time(data_dir, capsys):
    pond = buildlog.add("A pond colour picker", by="hers")
    food = buildlog.add("Restaurant dishes from screenshots", by="hers")
    loose = buildlog.add("An idea nobody has placed", by="keeper")
    # Naming a session that worked elsewhere does not file an item: only a hand does.
    _touch("2026-12-30.100000", ("routes/money.py", 5, 0))
    buildlog.note(loose["id"], "spark", "raised in 2026-12-30.100000")
    _refresh()
    assert projectlink.tagged("build") == {}

    assert _build_log(capsys, "project", str(pond["id"]), "journal", "observatory")[0] == 0
    assert _build_log(capsys, "project", str(food["id"]), "kitchen", "--by-owner")[0] == 0
    code, _, err = _build_log(capsys, "project", str(loose["id"]), "pondlife")
    assert code == 2 and "no such project" in err and "journal" in err

    _, out, _ = _build_log(capsys, "list", "--project", "journal")
    assert "A pond colour picker" in out and "[journal, observatory]" in out
    assert "Restaurant dishes" not in out
    _, out, _ = _build_log(capsys, "list", "--project", "none")
    assert "An idea nobody has placed" in out and "pond" not in out
    # Filed at the moment it is added, too.
    _, out, _ = _build_log(capsys, "add", "--title", "Budget rollover", "--by", "spark",
                           "--project", "money")
    assert projectlink.tagged("build")[str(json.loads(out)["id"])] == ["money"]
    # An owner's choice and an agent's are told apart in the record.
    conn = sqlstore.open_db()
    try:
        sources = dict(conn.execute(
            "SELECT subject, source FROM tags WHERE ns = 'project' AND subject IN (?, ?)",
            (f"build:{pond['id']}", f"build:{food['id']}")))
    finally:
        conn.close()
    assert sources == {f"build:{pond['id']}": "cricket", f"build:{food['id']}": "manual"}

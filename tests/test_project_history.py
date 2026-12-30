"""The Projects room's data (projecthistory.py, routes/project_history.py):
what was built when, by project, asked the way the page asks.

What these pin: a small history — two commits, a session, a build item — comes
back as the page draws it: each project's month-by-month commits and sessions,
one project close up with its files, sessions and live items, and the files
that change together with a file, each with its own project. A visitor and a
public mirror get nothing.
"""
import pytest
from flask import Flask

import buildlog
import config
import projectlink
import sqlstore
from routes import project_history

SESSION = "2026-12-30.100000"


def _commit(conn, sha, when, *paths):
    conn.execute("INSERT INTO commits (sha, repo, authored_ts, authored_at, author, subject)"
                 " VALUES (?, 'skeleton', 0, ?, 'a', 's')", (sha, when))
    for path in paths:
        found = conn.execute("SELECT id FROM files WHERE repo = 'skeleton' AND path = ?",
                             (path,)).fetchone()
        file_id = found[0] if found else conn.execute(
            "INSERT INTO files (repo, path) VALUES ('skeleton', ?)", (path,)).lastrowid
        conn.execute("INSERT OR IGNORE INTO file_paths (repo, path, file_id)"
                     " VALUES ('skeleton', ?, ?)", (path, file_id))
        conn.execute("INSERT INTO commit_files (sha, file_id, status) VALUES (?, ?, 'M')",
                     (sha, file_id))


@pytest.fixture
def client(data_dir, monkeypatch):
    """A minimal app with only these routes, over a small seeded history."""
    monkeypatch.setattr(config, "public_only", lambda: False)
    conn = sqlstore.open_db()
    try:
        _commit(conn, "a" * 40, "2026-11-03 10:00:00", "routes/cards.py", "routes/food.py",
                "docs/swarms.md")
        _commit(conn, "b" * 40, "2026-12-05 10:00:00", "routes/cards.py", "routes/threads.py")
        conn.execute("INSERT INTO sessions (id, title, lane, started, last_at)"
                     " VALUES (?, 'Card fixes', 'coding', '2026-12-05T09:00:00', '2026-12-05T11:00:00')",
                     (SESSION,))
        cards = conn.execute("SELECT id FROM files WHERE path = 'routes/cards.py'").fetchone()[0]
        conn.execute("INSERT INTO session_files (session_id, file_id, writes) VALUES (?, ?, 2)",
                     (SESSION, cards))
        sqlstore.begin_immediate(conn)
        projectlink.refresh(conn)
        conn.execute("COMMIT")
    finally:
        conn.close()
    item = buildlog.add("Card colours", by="hers")
    projectlink.assign(f"build:{item['id']}", ["journal"])
    app = Flask(__name__)
    project_history.register(app)
    return app.test_client()


def test_the_overview_counts_each_projects_commits_and_sessions_by_month(client):
    found = client.get("/api/observatory/terrain/projects").get_json()
    journal = next(p for p in found["projects"] if p["id"] == "journal")
    kitchen = next(p for p in found["projects"] if p["id"] == "kitchen")

    assert found["months"] == ["2026-11", "2026-12"]
    assert journal["commits"] == 2 and journal["sessions"] == 1 and journal["live_items"] == 1
    assert (journal["first"], journal["latest"]) == ("2026-11-03", "2026-12-05")
    assert found["timeline"]["journal"] == {"2026-11": {"commits": 1, "sessions": 0},
                                            "2026-12": {"commits": 1, "sessions": 1}}
    # One commit touched both projects: it counts once for each, and only there.
    assert kitchen["commits"] == 1 and found["timeline"]["kitchen"] == {
        "2026-11": {"commits": 1, "sessions": 0}}
    assert next(p for p in found["projects"] if p["id"] == "money")["commits"] == 0


def test_one_project_close_up_has_its_files_sessions_and_live_items(client):
    found = client.get("/api/observatory/terrain/projects/journal").get_json()

    assert found["files"][0] == {"path": "routes/cards.py", "commits": 2}
    assert {"path": "routes/threads.py", "commits": 1} in found["files"]
    assert all(changed["path"] != "routes/food.py" for changed in found["files"])
    [session] = found["sessions"]
    assert session["id"] == SESSION and session["title"] == "Card fixes" and session["also"] == []
    assert [item["title"] for item in found["items"]] == ["Card colours"]
    assert client.get("/api/observatory/terrain/projects/pondlife").status_code == 404


def test_the_files_that_change_together_come_with_their_own_projects(client):
    found = client.get("/api/observatory/terrain/projects/together?path=routes/cards.py").get_json()

    assert found["project"] == "journal" and found["commits"] == 2
    companions = {other["path"]: (other["project"], other["shared"]) for other in found["with"]}
    assert companions == {"routes/food.py": ("kitchen", 1), "routes/threads.py": ("journal", 1),
                          "docs/swarms.md": (None, 1)}
    assert client.get("/api/observatory/terrain/projects/together?path=nope.py").status_code == 404
    assert client.get("/api/observatory/terrain/projects/together").status_code == 400


def test_a_visitor_and_a_public_mirror_get_nothing(client, monkeypatch):
    monkeypatch.setattr(config, "public_only", lambda: True)
    for path in ("/api/observatory/terrain/projects", "/api/observatory/terrain/projects/journal",
                 "/api/observatory/terrain/projects/together?path=routes/cards.py"):
        assert client.get(path).status_code == 404

"""ear_show.py and the ear's show door: "pull up my coding sessions" turns
into a page of the app and a sentence to say.

What these pin, the way it's really used: her own spoken sentences, against a
session index shaped like the live one, each land on the right page — one
session by the words of its title, all of them, the Projects room, a project's
newest session when no title matches, a small model's pick when the words name
neither — and when the model can't tell either, every session opens and the ear
says so. Closed sessions and helpers are never picked, and nothing
from her words reaches an address but an id from the index. The door refuses
a wrong secret.
"""
import pytest
from flask import Flask

import ear_show
import llm
import notices
import projecthistory
import store
from routes import ear as ear_route
from routes import observatory

CODING_MODE = "2026-12-30.154758"
SPARK = "2026-12-30.151815"
THREADS = "2026-12-29.100000"
OLD_EAR = "2026-12-20.100000"
PERSONAL_EAR = "2026-12-30.120000"
KITCHEN_OLD = "2026-12-28.090000"
KITCHEN_NEW = "2026-12-29.090000"


@pytest.fixture
def index(data_dir, monkeypatch):
    seeded = {
        CODING_MODE: {"title": "spin: ear-coding-mode", "lane": "coding", "last_at": "2026-12-30T16:00:00"},
        SPARK: {"title": "Spark", "lane": "coding", "role": "spark_helper", "last_at": "2026-12-30T16:50:00"},
        THREADS: {"title": "Threads", "lane": "coding", "last_at": "2026-12-29T10:00:00", "running": True},
        OLD_EAR: {"title": "Ear coding mode, first try", "lane": "coding", "archived": "2026-12-21T00:00:00",
                  "last_at": "2026-12-20T10:00:00"},
        PERSONAL_EAR: {"title": "ear mode thoughts", "lane": "personal", "last_at": "2026-12-30T17:00:00"},
        KITCHEN_OLD: {"title": "Receipts", "lane": "coding", "last_at": "2026-12-28T09:00:00"},
        KITCHEN_NEW: {"title": "Grocery list fix", "lane": "coding", "last_at": "2026-12-29T09:00:00"},
    }
    (store.DATA_DIR / "bot_chats").mkdir(parents=True, exist_ok=True)
    with store.mutate("bot_chats/index", {}) as stored:
        stored.update(seeded)

    # The tags table lags an hour, so the project lookups are seeded here.
    def sessions(days=14, project_id=None):
        rows = [{"id": KITCHEN_NEW, "projects": ["kitchen"]}, {"id": KITCHEN_OLD, "projects": ["kitchen"]},
                {"id": CODING_MODE, "projects": ["journal", "workshop"]}, {"id": THREADS, "projects": ["journal"]}]
        return [row for row in rows if project_id is None or project_id in row["projects"]]
    monkeypatch.setattr(projecthistory, "sessions", sessions)
    monkeypatch.setattr(observatory, "_effective_running", lambda conv, entry: bool(entry.get("running")))
    asked = []
    monkeypatch.setattr(llm, "ask", lambda prompt, **kw: asked.append(prompt) or "0")
    monkeypatch.setattr(notices, "waiting", lambda index=None: [{"conv": KITCHEN_OLD}])
    seeded["_asked"] = asked
    return seeded


def test_one_session_is_found_by_the_words_of_its_title(index):
    shown = ear_show.resolve("Pull up the ear coding mode session.")
    assert shown["url"] == f"/observatory/ask?conv={CODING_MODE}"
    assert shown["say"] == "Opening spin: ear-coding-mode."


def test_all_her_sessions_open_the_sessions_page_with_counts(index):
    shown = ear_show.resolve("Pull up all of my coding sessions so that I can review them all")
    assert shown["url"] == "/observatory"
    assert "One is working, one is waiting on you." in shown["say"]


def test_which_projects_opens_the_projects_room_and_names_the_busiest(index):
    shown = ear_show.resolve("What projects are being currently worked on?")
    assert shown["url"] == "/terrain/projects"
    assert shown["say"] == "This week: Journal has two sessions, Kitchen two, Workshop one."


def test_a_project_named_opens_its_newest_session(index):
    shown = ear_show.resolve("pull up the kitchen session")
    assert shown["url"] == f"/observatory/ask?conv={KITCHEN_NEW}"
    assert "It has one other" in shown["say"]


def test_words_that_name_nothing_open_every_session_and_say_so(index):
    shown = ear_show.resolve("bring up the flibbertigibbet")
    assert shown["url"] == "/observatory"
    assert shown["say"].startswith("I couldn't tell which session")


def test_a_small_model_picks_when_the_words_name_no_title_or_project(index, monkeypatch):
    def pick(prompt, **kw):
        # It is shown the open sessions, numbered, with what each changed.
        numbered = [line for line in prompt.splitlines() if line[:1].isdigit()]
        assert all("Spark" not in line and "first try" not in line for line in numbered)
        return next(line.split(".")[0] for line in numbered if "Grocery list fix" in line)
    monkeypatch.setattr(llm, "ask", pick)
    shown = ear_show.resolve("pull up the one about the shopping")
    assert shown["url"] == f"/observatory/ask?conv={KITCHEN_NEW}"


def test_a_model_answer_that_is_not_a_listed_number_opens_every_session(index, monkeypatch):
    monkeypatch.setattr(llm, "ask", lambda prompt, **kw: "99, or maybe https://elsewhere.example")
    assert ear_show.resolve("pull up the one about the shopping")["url"] == "/observatory"


def test_closed_sessions_and_helpers_are_never_picked(index):
    assert ear_show.resolve("show me the spark chat")["url"] == "/observatory"
    assert ear_show.resolve("open the first try session")["url"] == "/observatory"


def test_the_door_answers_behind_the_secret(index, tmp_path, monkeypatch):
    monkeypatch.setenv("TULKU_STREAM_ROOT", str(tmp_path / "stream"))
    app = Flask(__name__)
    ear_route.register(app)
    client = app.test_client()
    assert client.post("/api/ear/show", json={"secret": "nope", "text": "pull up threads"}).status_code == 403
    body = client.post("/api/ear/show", json={"secret": ear_route._secret(),
                                              "text": "pull up the threads session"}).get_json()
    assert body["ok"] and body["url"] == f"/observatory/ask?conv={THREADS}"


def test_spark_can_put_a_page_on_her_screen_but_never_an_address(index):
    words, shown = ear_route._take_show(f"Here's that one. [[show: {CODING_MODE}]]")
    assert words == "Here's that one."
    assert shown["url"] == f"/observatory/ask?conv={CODING_MODE}"
    assert ear_route._take_show("All of them. [[show: all sessions]]")[1]["url"] == "/observatory"
    assert ear_route._take_show("[[show: projects]]")[1]["url"] == "/terrain/projects"
    # A closed session, or an address, is only words: it opens the Sessions page.
    assert ear_route._take_show(f"[[show: {OLD_EAR}]]")[1]["url"] == "/observatory"
    assert ear_route._take_show("[[show: https://elsewhere.example/]]")[1]["url"] == "/observatory"
    assert ear_route._take_show("No marker here.") == ("No marker here.", None)

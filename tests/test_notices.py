"""notices.py and the ear's notices door: the one list of what waits on her.

What these pin, the way it's really used: a session files questions, a sudo
request, a file to edit, or is blocked on a command, through the real filing
functions; each shows up once, named by its session, opening its chat beside
its terrain. Answered, it's gone. Asking again with something new changes the
key (that's how the ear knows a notice is fresh). Helpers and closed sessions
never wait on her. The door refuses a wrong secret.
"""
import pytest
from flask import Flask

import file_edits
import notices
import store
import sudo_requests
from routes import ear as ear_route
from routes import observatory, terrain

A, B, C, D = "2026-12-30.100000", "2026-12-30.110000", "2026-12-30.120000", "2026-12-30.130000"


def _seed(conv_id, **fields):
    (store.DATA_DIR / "bot_chats").mkdir(parents=True, exist_ok=True)
    with store.mutate("bot_chats/index", {}) as index:
        index[conv_id] = {"title": f"title {conv_id}", "lane": "coding", **fields}


@pytest.fixture
def quiet(data_dir, tmp_path, monkeypatch):
    """No session is ever woken; one readable build folder with a file in it."""
    monkeypatch.setattr(observatory, "queue_followup", lambda *a, **k: None)
    monkeypatch.setattr(sudo_requests, "_wake", lambda req: None)
    side = tmp_path / "side"
    side.mkdir()
    (side / ".env").write_text("KEY=\n")
    monkeypatch.setattr(observatory, "_terrain_repos", lambda: ())
    monkeypatch.setattr(terrain.buildlist, "repos", lambda: (
        {"id": "side", "name": "Side", "root": side},))
    return side


def _kinds():
    return sorted((n["conv"], n["kind"]) for n in notices.waiting())


def test_each_way_of_waiting_shows_once_and_goes_when_answered(quiet, monkeypatch):
    for conv in (A, B, C, D):
        _seed(conv)
    observatory.request_input(A, ["Blue or green?"], about="The pond needs a colour.")
    sudo = sudo_requests.file_request("reload", B, reason="new route")
    edit = file_edits.file_request(str(quiet / ".env"), C, reason="Put the key on line one")
    observatory._write_approvals(D, {"pending": {"tool": "Bash", "command": "rm build/old"}})

    found = notices.waiting()
    assert _kinds() == [(A, "questions"), (B, "sudo"), (C, "file"), (D, "approval")]
    by_conv = {n["conv"]: n for n in found}
    assert by_conv[A]["about"] == "The pond needs a colour."
    assert by_conv[A]["title"] == f"title {A}"
    assert by_conv[C]["about"] == "Put the key on line one"
    assert all(n["url"] == f"/observatory/ask?conv={n['conv']}" for n in found)

    # Answered, each one is gone.
    with store.mutate("bot_chats/index", {}) as index:
        observatory._clear_questions(index[A])
    sudo_requests.deny(sudo["id"])
    file_edits.dismiss(edit["id"])
    observatory._write_approvals(D, {"pending": None})
    assert notices.waiting() == []


def test_a_new_set_of_questions_is_a_new_notice(quiet):
    _seed(A)
    observatory.request_input(A, ["First?"], about="One.")
    first = notices.waiting()[0]["key"]
    observatory.request_input(A, ["First?"], about="One.")        # the same set again
    assert notices.waiting()[0]["key"] == first
    observatory.request_input(A, ["Second?"], about="Two.")
    assert notices.waiting()[0]["key"] != first


def test_helpers_and_closed_sessions_never_wait_on_her(quiet):
    _seed(A, role="spark_helper", awaiting_questions=["Helper asking?"])
    _seed(B, archived="2026-12-30T00:00:00", awaiting_questions=["Closed asking?"])
    _seed(C, lane="personal", awaiting_input="An older single-line question?")
    assert _kinds() == [(C, "questions")]


def test_a_plan_waiting_for_her_go_is_a_notice_until_she_says_go(quiet):
    _seed(A, spinoff_stage="plan")
    observatory.mark_plan_ready(A, "Build the pond in two phases.")
    [notice] = notices.waiting()
    assert (notice["kind"], notice["about"]) == ("plan", "Build the pond in two phases.")
    with store.mutate("bot_chats/index", {}) as index:
        index[A].pop("plan_ready")
    assert notices.waiting() == []


def test_two_sessions_asking_for_the_same_sudo_are_two_notices(quiet):
    _seed(A)
    _seed(B)
    sudo_requests.file_request("reload", A)
    sudo_requests.file_request("reload", B)
    assert _kinds() == [(A, "sudo"), (B, "sudo")]


def test_the_door_lists_them_behind_the_secret(quiet, tmp_path, monkeypatch):
    monkeypatch.setenv("TULKU_STREAM_ROOT", str(tmp_path / "stream"))
    app = Flask(__name__)
    ear_route.register(app)
    client = app.test_client()
    _seed(A)
    observatory.request_input(A, ["Ship it?"], about="Ready.")
    assert client.post("/api/ear/notices", json={"secret": "nope"}).status_code == 403
    body = client.post("/api/ear/notices", json={"secret": ear_route._secret()}).get_json()
    assert body["ok"] and [n["conv"] for n in body["notices"]] == [A]


def test_the_dots_are_who_is_waiting_working_or_lately_busy(quiet):
    from datetime import datetime
    _seed(A, awaiting_questions=["Ready?"], last_at="2026-12-30T09:00:00")
    _seed(B, running=True, last_at="2026-12-30T08:00:00")
    _seed(C, last_at="2026-12-30T11:50:00")                 # busy ten minutes ago
    _seed(D, last_at="2026-12-29T10:00:00")                 # yesterday: no dot
    _seed("2026-12-30.140000", role="spark_helper", running=True)   # helpers never
    dots = notices.active(now=datetime(2026, 12, 30, 12, 0))
    assert [(d["conv"], d["state"]) for d in dots] == [(A, "waiting"), (B, "working"), (C, "idle")]
    assert dots[0]["url"] == f"/observatory/ask?conv={A}"

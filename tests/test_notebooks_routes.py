"""The notebook page's API (routes/notebooks.py, docs/notebooks.md): the
quick typing box, the 24-hour window and its kind refusals, later notes, and
"talk it through" finding her open chat or starting one in the Personal room.
"""
import pytest
from flask import Flask

import store
from routes import notebooks, observatory
from tools.stream import notebookdb


@pytest.fixture
def client(data_dir, monkeypatch):
    monkeypatch.setattr(store, "CONTENT_DIR", data_dir / "tulku")
    (data_dir / "tulku").mkdir()
    notebookdb.define(data_dir / "tulku", "book", "Book notes", "writing/book/notes.md")
    app = Flask(__name__)
    app.config.update(TESTING=True)
    notebooks.register(app)
    return app.test_client()


def _old_entry(body):
    """An entry saved long ago — past its 24 hours, like every imported note."""
    return notebookdb.record(store.CONTENT_DIR, "book", "B", body, said_at="2026-08-20 09:50:00",
                             saved_at="2026-08-20 09:50:00", door="import")["id"]


def test_typing_box_saves_now_and_the_notebook_reads_back_in_order(client):
    old = _old_entry("the oldest note")
    added = client.post("/api/notebooks/book/add", json={"body": "a new  thought "}).get_json()
    assert added["body"] == "a new  thought " and added["door"] == "web" and added["editable"]
    page = client.get("/api/notebooks/book").get_json()
    assert [e["id"] for e in page["entries"]] == [old, added["id"]]
    assert page["entries"][0]["editable"] is False and page["entries"][0]["locks_at"]
    listed = client.get("/api/notebooks").get_json()["notebooks"]
    assert [(n["slug"], n["entries"], n["last_said_at"]) for n in listed] == [
        ("book", 2, added["ts"])]
    # It's in the vault file, and nothing was written to the journal.
    assert "> a new  thought " in (store.CONTENT_DIR.parent / "writing/book/notes.md").read_text()


def test_a_locked_entry_refuses_edit_and_delete_kindly_and_takes_a_note(client):
    old = _old_entry("the rain stops")
    for verb in ("update", "delete"):
        resp = client.post(f"/api/notebooks/book/{verb}", json={"id": old, "body": "x"})
        assert resp.status_code == 409
        body = resp.get_json()
        assert body["locked"] is True and "Add a note to it instead" in body["error"]
    note = client.post("/api/notebooks/book/note", json={"on": old, "body": "and then"}).get_json()
    assert note["reply_to"] == old and note["reply_context"]["snippet"] == "the rain stops"
    assert client.get("/api/notebooks/book").get_json()["entries"][0]["body"] == "the rain stops"


def test_a_fresh_entry_can_be_fixed_then_deleted(client):
    entry = client.post("/api/notebooks/book/add", json={"body": "teh algo"}).get_json()
    fixed = client.post("/api/notebooks/book/update", json={"id": entry["id"], "body": "the algo"})
    assert fixed.status_code == 200 and fixed.get_json()["edited"]
    assert client.post("/api/notebooks/book/delete", json={"id": entry["id"]}).status_code == 200
    assert client.get("/api/notebooks/book").get_json()["entries"] == []
    assert client.post("/api/notebooks/book/update",
                       json={"id": entry["id"], "body": "x"}).status_code == 404


def test_unknown_notebooks_and_entries_are_404(client):
    assert client.get("/api/notebooks/nope").status_code == 404
    assert client.post("/api/notebooks/nope/add", json={"body": "x"}).status_code == 404
    assert client.post("/api/notebooks/nope/talk").status_code == 404
    assert client.post("/api/notebooks/book/note",
                       json={"on": "2026-01-01.0101b", "body": "x"}).status_code == 404


def test_talk_starts_one_personal_chat_then_keeps_finding_it(client):
    first = client.post("/api/notebooks/book/talk").get_json()
    assert first["created"] is True
    entry = store.read("bot_chats/index", {})[first["conversation"]]
    assert entry["lane"] == "personal" and entry["notebook"] == "book"
    assert entry["title"] == "Book notes" and entry["journal"] is False
    again = client.post("/api/notebooks/book/talk").get_json()
    assert again == {"conversation": first["conversation"], "created": False}
    assert client.get("/api/notebooks").get_json()["notebooks"][0]["conversation"] == first["conversation"]
    # A closed chat isn't found; a new one is started.
    with store.mutate("bot_chats/index", {}) as index:
        index[first["conversation"]]["archived"] = True
    assert client.post("/api/notebooks/book/talk").get_json()["created"] is True

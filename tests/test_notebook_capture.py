"""A notebook chat (docs/notebooks.md): every on-the-record message she sends
is saved word for word in the notebook — before the model runs, through the
direct send and the queued/batched delivery alike — and nothing from it ever
becomes a journal card.

These drive the real observatory routes with the stub `claude` and the
recorded journal mint from test_observatory_routes.py; the notebook side is
the real engine writing into the test's database.
"""
import json
import sqlite3

import pytest

import store
from routes import notebooks, observatory
from tests.test_observatory_routes import (  # noqa: F401  (bot_client is a fixture)
    bot_client, _conv_log, _send, _sse_events)
from tools.stream import notebookdb


@pytest.fixture
def book(bot_client):
    """A notebook called `book`, and a chat with the notebook switch on."""
    content = store.CONTENT_DIR
    content.mkdir(parents=True, exist_ok=True)
    notebookdb.define(content, "book", "Book notes", "writing/book/notes.md")
    conv_id = bot_client.post("/api/observatory/conversations",
                              json={"title": "Book", "lane": "personal"}).get_json()["id"]
    resp = bot_client.post(f"/api/observatory/conversation/{conv_id}/settings",
                           json={"notebook": "book"})
    assert resp.status_code == 200 and resp.get_json()["conversation"]["notebook"] == "book"
    return conv_id


def _entries():
    conn = sqlite3.connect(store.DATA_DIR / "exo.db")
    try:
        return conn.execute(
            "SELECT who, body, door, session, reply_to, id FROM notebook_entries ORDER BY seq").fetchall()
    finally:
        conn.close()


def test_a_notebook_chat_saves_her_words_and_never_the_journal(bot_client, book, monkeypatch):
    # Saved before the model runs: fail the spawn, and the entry is already there.
    spawned = []
    real_spawn = observatory._spawn

    def spawn(*args, **kwargs):
        spawned.append(len(_entries()))
        return real_spawn(*args, **kwargs)

    monkeypatch.setattr(observatory, "_spawn", spawn)
    # Even with the journal switch on too, notebook wins.
    bot_client.post(f"/api/observatory/conversation/{book}/settings", json={"journal": True})
    _sse_events(_send(bot_client, text="the rain stops  in their watershed", conversation_id=book))
    _sse_events(_send(bot_client, text="a private aside", record=False, conversation_id=book))
    _sse_events(_send(bot_client, text="/compact", conversation_id=book))

    assert [(who, body, door, session) for who, body, door, session, _, _ in _entries()] == [
        ("B", "the rain stops  in their watershed", "chat", book)]
    assert spawned and spawned[0] == 1
    assert bot_client._mints == []
    first = [e for e in _conv_log(book) if e["type"] == "user"][0]
    assert first["journaled"] is True
    notes = (store.CONTENT_DIR.parent / "writing/book/notes.md").read_text(encoding="utf-8")
    assert "> the rain stops  in their watershed" in notes and "private aside" not in notes


def test_queued_messages_reach_the_notebook_through_the_batched_delivery(bot_client, book):
    rows = [
        {"kind": "B", "text": "first thought", "record": True, "mode": "queue", "at": None},
        {"kind": "B", "text": "kept to myself", "record": False, "mode": "queue", "at": None},
        {"kind": "B", "text": "/clear", "record": True, "mode": "queue", "at": None},
        {"kind": "B", "text": "second thought", "record": True, "mode": "queue", "at": None},
    ]
    log_path = store.DATA_DIR / "bot_chats" / f"{book}.jsonl"
    observatory._deliver_lines(book, log_path, rows, conv_journals=False)
    assert [body for _, body, *_ in _entries()] == ["first thought", "second thought"]
    assert bot_client._mints == []


def test_keeping_a_highlight_in_a_notebook_chat_saves_the_quote_and_her_note(bot_client, book):
    _sse_events(_send(bot_client, text="what if the rain came with the algo", conversation_id=book))
    resp = bot_client.post(f"/api/observatory/conversation/{book}/journal-highlight", json={
        "quote": "the huckleberries grow because it makes the rain", "note": "wow add this",
        "who": "K", "turn": 0, "start": 0, "end": 10})
    assert resp.status_code == 200 and resp.get_json()["notebook"] == "book"
    entries = _entries()
    quote, note = entries[-2], entries[-1]
    assert quote[:3] == ("K", "the huckleberries grow because it makes the rain", "highlight")
    assert note[:2] == ("B", "wow add this") and note[4] == quote[5]
    # ✦ on a whole reply keeps it the same way.
    assert bot_client.post(f"/api/observatory/conversation/{book}/journal-output",
                           json={"text": "a whole reply"}).status_code == 200
    assert _entries()[-1][:3] == ("K", "a whole reply", "highlight")
    assert bot_client._mints == []
    mark = [e for e in _conv_log(book) if e["type"] == "journal-highlight"][0]
    assert mark["notebook"] == "book" and mark["card"] == quote[5]


def test_the_notebook_switch_refuses_an_unknown_notebook_and_turns_off(bot_client, book):
    resp = bot_client.post(f"/api/observatory/conversation/{book}/settings",
                           json={"notebook": "nope"})
    assert resp.status_code == 400
    assert store.read("bot_chats/index", {})[book]["notebook"] == "book"
    bot_client.post(f"/api/observatory/conversation/{book}/settings", json={"notebook": None})
    assert "notebook" not in store.read("bot_chats/index", {})[book]


def test_a_failed_notebook_save_is_logged_not_lost(bot_client, book, monkeypatch):
    def broken(*args, **kwargs):
        raise notebookdb.NotebookError("disk gone")

    monkeypatch.setattr(notebookdb, "record", broken)
    _sse_events(_send(bot_client, text="words that must leave a trace", conversation_id=book))
    failures = (store.CONTENT_DIR / ".keeper" / "capture-failures.jsonl").read_text()
    assert "words that must leave a trace" in failures
    assert [e for e in _conv_log(book) if e["type"] == "user"][0]["journaled"] is False

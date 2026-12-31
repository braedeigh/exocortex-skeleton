"""The ear on her phone (routes/ear_phone.py, ear_hearing.py): sound in,
words read with the room ear's rules, and a finished entry sent down the
same road the room ear's entries take.

The speech model itself never runs here: the hearing server is the room
ear's own (tools/ear/voice/hear.py) started with a fake transcribe, so what
is tested is the plumbing between phone, server and journal."""
from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest
from flask import Flask

import config
import ear_hearing
import store
from routes import ear as ear_route
from routes import ear_phone
from tools.stream import stream

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools" / "ear" / "voice"))
import hear  # noqa: E402


@pytest.fixture
def client(data_dir, tmp_path, monkeypatch):
    monkeypatch.setenv("TULKU_STREAM_ROOT", str(tmp_path / "stream"))
    app = Flask(__name__)
    app.config.update(TESTING=True)
    ear_route.register(app)
    ear_phone.register(app)
    return app.test_client()


@pytest.fixture
def hearing(monkeypatch):
    """A real hearing server on a free port whose 'model' returns whatever
    the test queued next, so the phone door's whole path runs."""
    queued = []
    listener = hear.Listener(transcribe=lambda sound: queued.pop(0))
    server = hear.make_server(listener, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(config, "EAR_HEARING_PORT", server.server_address[1])
    monkeypatch.setattr(ear_hearing, "_start", lambda: pytest.fail("a running server must not be started again"))
    yield queued
    server.shutdown()


SOUND = bytes(2 * 16000)     # a second of silence; the fake model ignores it


@pytest.mark.parametrize("spoken, expect", [
    ("I finally fixed the gate.", {"kind": "note", "closes": False, "exits": []}),
    ("The gate is fixed, send it.", {"kind": "note", "closes": True, "before": "The gate is fixed", "exits": []}),
    ("Hi house, dim the lamp. Send it.", {"kind": "house", "words": "dim the lamp. Send it.", "closes": True,
                                          "before": "dim the lamp.", "exits": []}),
    ("Hey exo what time is it", {"kind": "command", "words": "what time is it"}),
    ("Thanks house.", {"exits": ["house"]}),
    ("Back to journaling.", {"exits": ["house", "spark"]}),
    ("Thanks for watching.", {"worth": False}),
])
def test_sound_from_the_phone_is_heard_and_read_with_the_room_ears_rules(client, hearing, spoken, expect):
    hearing.append(spoken)
    resp = client.post("/api/ear/phone/hear", data=SOUND, content_type="application/octet-stream")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["text"] == spoken
    assert {key: body[key] for key in expect} == expect


def test_bad_sound_is_refused_before_the_hearing_is_asked(client, hearing):
    assert client.post("/api/ear/phone/hear", data=b"\x00\x01\x02",
                       content_type="application/octet-stream").status_code == 400


def test_a_held_thought_becomes_a_card_from_the_phone_and_the_keeper_answers_under_it(client, tmp_path, monkeypatch):
    from routes import observatory
    keeper = "2026-03-04.030000"
    (store.DATA_DIR / "bot_chats").mkdir(parents=True, exist_ok=True)
    store.write("bot_chats/index", {keeper: {"bot": "keeper", "pinned": True, "last_at": "2026-03-04T09:00:00",
                                             "running": False}})
    chats = tmp_path / "chats"; chats.mkdir()
    monkeypatch.setattr(observatory, "_chats_dir", lambda: chats)
    monkeypatch.setattr(observatory, "begin_turn", lambda cid, text, record=True, **kw: {"ok": True, "start_offset": 0})

    sent = client.post("/api/ear/phone/send", json={"text": "the gate is fixed", "kind": "note",
                                                    "closed_by": "command"}).get_json()
    card = stream.read_card(sent["id"])
    assert (card.who, card.body, card.tags) == ("B", "the gate is fixed", ["voice", "via:phone"])
    assert sent["pending"]["conv"] == keeper

    (chats / f"{keeper}.jsonl").write_text('{"type": "result", "result": "Well done with the gate."}\n')
    answered = client.post("/api/ear/phone/reply", json=sent["pending"]).get_json()
    assert answered == {"done": True, "reply": "Well done with the gate."}
    replies = [c for c in stream.load_all_cards() if c.reply_to == sent["id"]]
    assert [(c.who, c.body) for c in replies] == [("K", "Well done with the gate.")]

    # And she can take it back from the phone, the answer with it.
    gone = client.post("/api/ear/phone/delete", json={"card": sent["id"]}).get_json()
    assert gone["ok"] and stream.load_all_cards() == []


def test_off_the_record_the_keeper_hears_and_answers_but_nothing_reaches_the_journal(client, tmp_path, monkeypatch):
    from routes import observatory
    keeper = "2026-03-04.030000"
    (store.DATA_DIR / "bot_chats").mkdir(parents=True, exist_ok=True)
    store.write("bot_chats/index", {keeper: {"bot": "keeper", "pinned": True, "last_at": "2026-03-04T09:00:00",
                                             "running": False}})
    chats = tmp_path / "chats"; chats.mkdir()
    monkeypatch.setattr(observatory, "_chats_dir", lambda: chats)
    asked = []
    monkeypatch.setattr(observatory, "begin_turn",
                        lambda cid, text, record=True, **kw: asked.append(text) or {"ok": True, "start_offset": 0})

    # Closed by quiet, even: with no card to keep it, the Keeper is still asked.
    sent = client.post("/api/ear/phone/send", json={"text": "something private", "kind": "note",
                                                    "closed_by": "silence", "record": False}).get_json()
    assert sent["id"] is None and sent["off_record"] and sent["pending"]["conv"] == keeper
    assert asked and asked[0].endswith("something private")

    (chats / f"{keeper}.jsonl").write_text('{"type": "result", "result": "I hear you."}\n')
    assert client.post("/api/ear/phone/reply", json=sent["pending"]).get_json()["reply"] == "I hear you."
    assert stream.load_all_cards() == []

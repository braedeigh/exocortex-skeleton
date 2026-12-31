"""The ear (tools/ear + routes/ear.py): a listener in the room hears speech,
transcribes it locally, and each utterance becomes a journal card.

Three things that can silently break, each proven the way it's used:
  - the segmenter cuts a stream of frames into the utterances a person
    actually spoke (no clipping, no runaway monologue, no cough-triggers);
  - the wake-phrase parser tells "hey exo" commands from thoughts in the
    spellings Whisper really produces;
  - the server door refuses the wrong secret, mints a B card marked with
    how it came in and from which device, on the day it was spoken, and
    answers a command;
  - the draft holds an entry across pauses and closes it two ways: "send it"
    (a reply is spoken) or a minute of quiet (saved without a word);
  - an entry sent on purpose goes to the pinned Keeper session off the
    record, the Keeper's reply comes back through the polled reply door and
    is kept as a K card under the entry; a silent save asks nobody;
  - the LIFX light's packets read back as what was sent;
  - "hi house" switches the ear to the house: words gather until "send it",
    go to the house fairy off the record (never a card), are answered in
    House's own voice, and the ear listens for the house a while after; a
    house entry left in silence is never sent;
  - a transcript the server couldn't take is spooled and replayed, in order.
No microphone, no Whisper: frames are synthetic, the network is a fake.
"""
import json
import math
import pathlib
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

import pytest
from flask import Flask

import store
from routes import ear as ear_route
from tools.ear import draft as drafting
from tools.ear import ear as ear_tool
from tools.ear import lifx_light, segmenter, wake
from tools.ear import popup as ear_popup
from tools.ear import window as ear_window
from tools.stream import stream

FRAME = int(16000 * 0.03)


def quiet(frames, level=0.001):
    return [[level] * FRAME for _ in range(frames)]


def voice(frames, level=0.2):
    # a steady tone, loud enough to count as speech
    return [[level * math.sin(i / 3.0) for i in range(FRAME)] for _ in range(frames)]


def run(cutter, frames):
    out = [s for s in (cutter.feed(f) for f in frames) if s is not None]
    tail = cutter.flush()
    return out + ([tail] if tail else [])


# ---- segmenter -------------------------------------------------------------

def test_one_utterance_between_silences_comes_out_whole_with_preroll():
    cutter = segmenter.Segmenter(threshold=0.01)
    # 1 s quiet, 2 s voice, 2 s quiet
    segments = run(cutter, quiet(33) + voice(67) + quiet(67))
    assert len(segments) == 1
    seg = segments[0]
    # it started a little BEFORE the voice did (the pre-roll keeps the first syllable)
    assert 0.99 - 0.31 <= seg.started_at <= 0.99
    # and it closed after the 1.2 s of quiet, not at the end of the stream
    assert 2.99 + 1.1 <= seg.ended_at <= 2.99 + 1.4
    assert len(seg.samples) == pytest.approx((seg.ended_at - seg.started_at) * 16000, rel=0.02)


def test_a_single_click_does_not_open_an_utterance():
    cutter = segmenter.Segmenter(threshold=0.01)
    segments = run(cutter, quiet(20) + voice(1) + quiet(60) + voice(2) + quiet(60))
    assert segments == []


def test_a_pause_between_words_does_not_split_the_sentence():
    cutter = segmenter.Segmenter(threshold=0.01, end_silence_seconds=1.2)
    # talk, half a second of breath, talk again, then real silence
    segments = run(cutter, quiet(10) + voice(30) + quiet(16) + voice(30) + quiet(60))
    assert len(segments) == 1


def test_a_monologue_is_cut_at_the_cap_and_continues_in_the_next_segment():
    cutter = segmenter.Segmenter(threshold=0.01, max_seconds=3.0)
    segments = run(cutter, quiet(10) + voice(250) + quiet(60))   # 7.5 s of talking
    assert len(segments) == 3
    assert all(s.ended_at - s.started_at <= 3.0 + 0.35 for s in segments)


def test_threshold_is_measured_from_the_room_but_never_below_the_floor():
    assert segmenter.calibrate_threshold(quiet(50, level=0.02)) == pytest.approx(0.06)
    assert segmenter.calibrate_threshold(quiet(50, level=0.0001)) == 0.006


# ---- wake phrase ------------------------------------------------------------

@pytest.mark.parametrize("line, kind, text", [
    ("Hey Exo, add rice to the list.", "command", "add rice to the list."),
    ("hey echo what's on my calendar", "command", "what's on my calendar"),
    ("Okay, X.O. turn off the lamp", "command", "turn off the lamp"),
    ("Hey exo", "command", ""),
    ("I think the exo should remember this.", "note", "I think the exo should remember this."),
    ("Hey, it's getting dark early now.", "note", "Hey, it's getting dark early now."),
    # "hi house" opens a conversation with the home, as the transcribers spell it.
    ("Hi house, dim the lamp.", "house", "dim the lamp."),
    ("Hello, House. Make it warm.", "house", "Make it warm."),
    ("hello house", "house", ""),
    ("Hiya house lights off", "house", "lights off"),
    ("Okay, house, turn on the living room.", "house", "turn on the living room."),
    ("hi haus", "house", ""),
    ("High house.", "house", ""),
    ("High house, can you turn on both of my light bulbs?", "house", "can you turn on both of my light bulbs?"),
    ("Hi, how's it going?", "note", "Hi, how's it going?"),
    ("Hi, how is the house so cold", "note", "Hi, how is the house so cold"),
    ("Hello householders of the world.", "note", "Hello householders of the world."),
])
def test_wake_phrase_tells_commands_from_thoughts(line, kind, text):
    assert wake.parse(line) == wake.Heard(kind=kind, text=text)


def test_whisper_silence_signoffs_are_not_worth_keeping():
    assert not ear_tool.worth_keeping("Thank you.")
    assert not ear_tool.worth_keeping("  ")
    assert ear_tool.worth_keeping("Thank you for the soup, I liked it.")


# ---- the server door --------------------------------------------------------

@pytest.fixture
def client(data_dir, tmp_path, monkeypatch):
    monkeypatch.setenv("TULKU_STREAM_ROOT", str(tmp_path / "stream"))
    app = Flask(__name__)
    app.config.update(TESTING=True)
    ear_route.register(app)
    return app.test_client()


def test_wrong_secret_is_refused_and_nothing_is_recorded(client):
    resp = client.post("/api/ear/heard", json={"secret": "nope", "text": "hello"})
    assert resp.status_code == 403
    assert stream.load_all_cards() == []


def test_a_thought_becomes_a_journal_card_on_the_day_it_was_said(client):
    secret = ear_route._secret()
    resp = client.post("/api/ear/heard", json={
        "secret": secret, "text": "the bread needs a longer proof", "kind": "note",
        "heard_at": "2026-03-04T09:15:00", "device": "kitchen-mac",
    })
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] and body["kind"] == "note" and body["reply"] == ""
    card = stream.read_card(body["id"])
    assert card.who == "B"
    assert card.body == "the bread needs a longer proof"
    assert card.tags == ["voice", "via:kitchen-mac"]
    assert card.ts.startswith("2026-03-04 09:15")
    assert body["id"].startswith("2026-03-04.0915b")


def test_a_command_is_recorded_and_answered(client):
    resp = client.post("/api/ear/heard", json={
        "secret": ear_route._secret(), "text": "add rice to the list", "kind": "command",
    })
    body = resp.get_json()
    assert body["kind"] == "command" and body["reply"]
    assert stream.read_card(body["id"]).tags == ["voice", "via:unknown", "exo-command"]


def test_the_device_name_is_made_safe_for_a_tag(client):
    resp = client.post("/api/ear/heard", json={
        "secret": ear_route._secret(), "text": "hi", "device": "Owner's Mac, [Kitchen]",
    })
    assert stream.read_card(resp.get_json()["id"]).tags == ["voice", "via:owner-s-mac-kitchen"]


def test_deleting_takes_the_entry_and_the_keepers_answer_out_and_refuses_anything_else(client):
    """The delete door. It must take the Keeper's answer out along with the
    entry — a reply left behind would hang under nothing — and it must only
    ever reach a card the ear itself made, because the secret it checks
    belongs to the listening machine, not to the owner."""
    secret = ear_route._secret()
    entry = client.post("/api/ear/heard", json={
        "secret": secret, "text": "the bread needs a longer proof",
        "heard_at": "2026-03-04T09:15:00", "device": "kitchen-mac"}).get_json()
    answer = stream.record(who="K", body="I heard the bread rose.", reply_to=entry["id"],
                           tags=["voice", "via:kitchen-mac"],
                           ts=datetime(2026, 3, 4, 9, 16, 0))
    typed = stream.record(who="B", body="a thought typed in the journal itself",
                          ts=datetime(2026, 3, 4, 9, 17, 0))

    assert client.post("/api/ear/delete", json={"secret": "nope", "card": entry["id"]}).status_code == 403
    assert client.post("/api/ear/delete", json={"secret": secret}).status_code == 400
    refused = client.post("/api/ear/delete", json={"secret": secret, "card": typed})
    assert refused.status_code == 403, "not an entry from the ear: this door must not reach it"
    assert stream.card_exists(typed)

    resp = client.post("/api/ear/delete", json={"secret": secret, "card": entry["id"]})
    assert resp.status_code == 200 and resp.get_json()["ok"]
    assert set(resp.get_json()["deleted"]) == {entry["id"], answer}
    assert not stream.card_exists(entry["id"]), "the entry is out of the journal"
    assert not stream.card_exists(answer), "and the Keeper's answer went with it"
    assert stream.card_exists(typed), "nothing else was touched"

    # asking again is the outcome she wanted, not an error
    again = client.post("/api/ear/delete", json={"secret": secret, "card": entry["id"]})
    assert again.status_code == 200 and again.get_json()["ok"]


def _pin_keeper(conv_id="2026-03-04.030000"):
    (store.DATA_DIR / "bot_chats").mkdir(parents=True, exist_ok=True)
    store.write("bot_chats/index", {conv_id: {"bot": "keeper", "pinned": True, "last_at": "2026-03-04T09:00:00",
                                              "running": False}})
    return conv_id


def test_an_entry_sent_on_purpose_goes_to_the_keeper_off_the_record(client, monkeypatch):
    from routes import observatory
    conv_id = _pin_keeper()
    started = []
    monkeypatch.setattr(observatory, "begin_turn",
                        lambda cid, text, record=True, **kw: started.append((cid, text, record)) or {"ok": True, "start_offset": 1234})
    resp = client.post("/api/ear/heard", json={
        "secret": ear_route._secret(), "text": "the bread finally rose", "kind": "note",
        "closed_by": "command", "device": "kitchen-mac",
    })
    body = resp.get_json()
    since = body["pending"].pop("since")             # when it went: the working steps count from here
    assert body["pending"] == {"conv": conv_id, "offset": 1234, "card": body["id"]} and since.startswith("20")
    assert body["reply"] == ""
    (cid, text, record), = started
    assert cid == conv_id and record is False, "the ear minted the B card; the turn must not mint another"
    assert text.endswith("the bread finally rose") and "read out loud" in text


def test_the_keepers_reply_is_fetched_once_the_turn_ends_and_kept_under_the_entry(client, tmp_path, monkeypatch):
    from routes import observatory
    conv_id = _pin_keeper()
    chats = tmp_path / "chats"; chats.mkdir()
    monkeypatch.setattr(observatory, "_chats_dir", lambda: chats)
    log = chats / f"{conv_id}.jsonl"
    log.write_text('{"type": "result", "result": "an older reply"}\n')
    offset = log.stat().st_size
    entry = client.post("/api/ear/heard", json={"secret": ear_route._secret(), "text": "the bread rose"}).get_json()

    # still thinking: no result past the offset, and the turn is running
    monkeypatch.setattr(observatory, "_effective_running", lambda cid, meta: True)
    poll = {"secret": ear_route._secret(), "conv": conv_id, "offset": offset, "card": entry["id"], "device": "kitchen-mac"}
    assert client.post("/api/ear/reply", json=poll).get_json() == {"done": False}, "no `since`, no steps"

    with log.open("a") as fh:
        fh.write('{"type": "assistant", "text": ""}\n{"type": "result", "result": " The kitchen was kind today. "}\n')
    body = client.post("/api/ear/reply", json=poll).get_json()
    assert body == {"done": True, "reply": "The kitchen was kind today."}
    answer = next(c for c in stream.load_all_cards() if c.who == "K")
    assert answer.reply_to == entry["id"] and answer.body == "The kitchen was kind today."
    assert answer.tags == ["voice", "via:kitchen-mac"]


def test_a_turn_that_died_without_a_reply_ends_the_wait(client, tmp_path, monkeypatch):
    from routes import observatory
    conv_id = _pin_keeper()
    chats = tmp_path / "chats"; chats.mkdir()
    monkeypatch.setattr(observatory, "_chats_dir", lambda: chats)
    monkeypatch.setattr(observatory, "_effective_running", lambda cid, meta: False)
    body = client.post("/api/ear/reply", json={"secret": ear_route._secret(), "conv": conv_id, "offset": 0, "card": "x"}).get_json()
    assert body == {"done": True, "reply": ""}
    assert stream.load_all_cards() == []


@pytest.mark.parametrize("setup, sentence", [
    ("none", "isn't awake"),
    ("busy", "is busy"),
])
def test_when_the_keeper_cannot_take_it_she_still_hears_that_it_saved(client, monkeypatch, setup, sentence):
    from routes import observatory
    if setup == "busy":
        _pin_keeper()
        monkeypatch.setattr(observatory, "begin_turn",
                            lambda *a, **kw: {"ok": False, "status": 409, "body": {"busy": True}})
    body = client.post("/api/ear/heard", json={
        "secret": ear_route._secret(), "text": "a thought", "kind": "note", "closed_by": "command",
    }).get_json()
    assert "pending" not in body and body["reply"].startswith("Saved.") and sentence in body["reply"]
    assert [c.who for c in stream.load_all_cards()] == ["B"]


def test_an_entry_closed_by_silence_asks_nobody(client, monkeypatch):
    from routes import observatory
    _pin_keeper()
    monkeypatch.setattr(observatory, "begin_turn", lambda *a, **kw: pytest.fail("the Keeper must not be asked"))
    resp = client.post("/api/ear/heard", json={
        "secret": ear_route._secret(), "text": "remember the lease", "kind": "note", "closed_by": "silence",
    })
    assert resp.get_json()["reply"] == "" and "pending" not in resp.get_json()


def test_a_house_request_goes_to_the_house_fairy_off_the_record_and_never_into_the_journal(client, tmp_path, monkeypatch):
    from routes import observatory
    keeper = _pin_keeper()
    chats = tmp_path / "chats"; chats.mkdir()
    monkeypatch.setattr(observatory, "_chats_dir", lambda: chats)
    (store.DATA_DIR / "home").mkdir(parents=True)
    (store.DATA_DIR / "home" / "house.md").write_text("The lamp is by the bed.")
    started = []
    monkeypatch.setattr(observatory, "begin_turn",
                        lambda cid, text, record=True, **kw: started.append((cid, text, record)) or {"ok": True, "start_offset": 77})
    ask = {"secret": ear_route._secret(), "text": "dim the lamp", "kind": "house", "closed_by": "command",
           "device": "kitchen-mac"}
    first = client.post("/api/ear/heard", json=ask).get_json()
    second = client.post("/api/ear/heard", json={**ask, "text": "now turn it off"}).get_json()

    # One house session, made on first need and found again after, beside the
    # Keeper's and never mistaken for it.
    house = first["pending"]["conv"]
    assert house != keeper and second["pending"]["conv"] == house
    assert first["pending"]["kind"] == "house" and first["id"] is None
    entry = store.read("bot_chats/index")[house]
    assert (entry["bot"], entry["lane"], entry["model"], entry["journal"]) == ("house", "personal", "haiku", False)
    assert not entry.get("pinned"), "the one pinned session is the Keeper's: the Keeper tab opens it"
    pinned = [cid for cid, meta in store.read("bot_chats/index").items() if meta.get("pinned")]
    assert pinned == [keeper]
    bash = [tool for tool in entry["allowed_tools"] if tool.startswith("Bash")]
    assert bash == [f"Bash({ear_route._house_command()}:*)"] and bash[0].endswith("scripts/house.py:*)")
    prompt = pathlib.Path(entry["system_prompt_file"]).read_text()
    assert "The lamp is by the bed." in prompt and ear_route._house_command() + " set" in prompt
    assert "{HOUSE_COMMAND}" not in prompt and "KEEPER_SESSION_ACTIVE" not in prompt

    assert [(cid, record) for cid, _text, record in started] == [(house, False), (house, False)]
    assert started[0][1].endswith("dim the lamp") and "read out loud" in started[0][1]
    assert stream.load_all_cards() == [], "no B card for a house request"

    # House's answer comes back through the reply door, and no K card is kept.
    log = chats / f"{house}.jsonl"
    log.write_text('{"type": "result", "result": " Dimmed it. "}\n')
    body = client.post("/api/ear/reply", json={"secret": ear_route._secret(), "conv": house, "offset": 0,
                                               "card": "", "device": "kitchen-mac"}).get_json()
    assert body == {"done": True, "reply": "Dimmed it."}
    assert stream.load_all_cards() == []


def test_a_house_session_made_pinned_before_is_unpinned_so_the_keeper_tab_is_the_keepers_again(client, monkeypatch):
    from routes import observatory
    keeper = _pin_keeper()
    with store.mutate("bot_chats/index", {}) as index:
        index["2026-12-30.153758"] = {"bot": "house", "pinned": True, "last_at": "2026-12-30T15:40:00"}
    assert ear_route._house_conversation(create=False) == "2026-12-30.153758"
    pinned = [cid for cid, meta in store.read("bot_chats/index").items() if meta.get("pinned")]
    assert pinned == [keeper]


def test_when_the_house_cannot_take_it_she_hears_so_at_once(client, tmp_path, monkeypatch):
    from routes import observatory
    (store.DATA_DIR / "bot_chats").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(observatory, "_chats_dir", lambda: tmp_path)
    monkeypatch.setattr(observatory, "begin_turn", lambda *a, **kw: {"ok": False, "status": 409, "body": {"busy": True}})
    body = client.post("/api/ear/heard", json={"secret": ear_route._secret(), "text": "lights off",
                                               "kind": "house"}).get_json()
    assert "pending" not in body and "busy" in body["reply"]
    assert stream.load_all_cards() == []


def _spark_chat(tmp_path, monkeypatch, running=True):
    """Spark's session in a test: made the real way (spark_session), its
    chat log in a temp folder, the mailbox real, and the turn starter
    recorded instead of run. Returns (conv, log path, drained convs)."""
    import spark_session
    from routes import observatory
    monkeypatch.delenv("EXOCORTEX_CONV_ID", raising=False)   # the web server never has it
    (store.DATA_DIR / "bot_chats").mkdir(parents=True, exist_ok=True)
    chats = tmp_path / "chats"; chats.mkdir()
    monkeypatch.setattr(observatory, "_chats_dir", lambda: chats)
    drained = []
    monkeypatch.setattr(observatory, "drain_inbox", lambda conv, **kw: drained.append(conv) or True)
    monkeypatch.setattr(observatory, "_effective_running", lambda conv, entry: running)
    conv = spark_session.ensure_helper()
    log = chats / f"{conv}.jsonl"
    log.write_text('{"type": "user", "text": "an earlier typed message"}\n')
    return conv, log, drained


def test_words_for_spark_reach_it_verbatim_through_its_mailbox_and_the_reply_is_the_one_to_them(client, tmp_path, monkeypatch):
    import peermail
    conv, log, drained = _spark_chat(tmp_path, monkeypatch)
    ask = {"secret": ear_route._secret(), "text": "Tell the phone session the chip is too small.",
           "kind": "spark", "closed_by": "command", "device": "kitchen-mac"}
    body = client.post("/api/ear/heard", json=ask).get_json()

    # Off the record and out of the journal: no card, her words in Spark's
    # mailbox as hers, exactly as heard, after a note on how they came.
    assert body["id"] is None and body["kind"] == "spark" and stream.load_all_cards() == []
    pending = body["pending"]
    assert pending["conv"] == conv and drained == [conv]
    (row,) = peermail.waiting(conv)
    assert (row["kind"], row["record"], row["id"]) == ("B", 0, pending["mail"])
    assert row["text"].endswith("\n\nTell the phone session the chip is too small.")
    assert "read out loud" in row["text"] and ear_route.LEAVE_MARKER in row["text"]

    def poll():
        return client.post("/api/ear/reply", json={"secret": ear_route._secret(), "device": "kitchen-mac",
                                                   **pending}).get_json()

    # Spark was busy: the turn already running ends first, and its words are
    # not the answer to hers. Until her message is in the chat, keep waiting.
    with log.open("a") as fh:
        fh.write('{"type": "result", "result": "The answer to something else."}\n')
    assert poll() == {"done": False, "steps": []}
    with log.open("a") as fh:
        fh.write(json.dumps({"type": "user", "text": row["text"], "mail_id": row["id"], "off_record": True}) + "\n")
        fh.write('{"type": "assistant", "message": {"content": []}}\n')
    assert poll() == {"done": False, "steps": []}
    with log.open("a") as fh:
        fh.write('{"type": "result", "result": " Passed it on to the phone session, in your words. "}\n')
    assert poll() == {"done": True, "reply": "Passed it on to the phone session, in your words."}
    assert stream.load_all_cards() == [], "no K card for Spark's answer"


def test_a_spark_entry_closed_by_silence_still_goes_and_spark_is_told_how_it_closed(client, tmp_path, monkeypatch):
    import peermail
    conv, _log, _drained = _spark_chat(tmp_path, monkeypatch)
    body = client.post("/api/ear/heard", json={"secret": ear_route._secret(), "text": "maybe the ear should",
                                               "kind": "spark", "closed_by": "silence"}).get_json()
    assert body["closed_by"] == "silence" and body["pending"]["mail"]
    (row,) = peermail.waiting(conv)
    assert "didn't say \"send it\"" in row["text"] and "not read out" in row["text"]
    assert row["text"].endswith("maybe the ear should")


def test_a_fairy_can_send_the_ear_back_to_journaling_by_understanding_her(client, tmp_path, monkeypatch):
    conv, log, _drained = _spark_chat(tmp_path, monkeypatch, running=False)
    pending = client.post("/api/ear/heard", json={"secret": ear_route._secret(), "text": "ok I'm done with code stuff",
                                                  "kind": "spark", "closed_by": "command"}).get_json()["pending"]
    import peermail
    (row,) = peermail.waiting(conv)
    with log.open("a") as fh:
        fh.write(json.dumps({"type": "user", "text": row["text"], "mail_id": row["id"]}) + "\n")
        fh.write(json.dumps({"type": "result", "result": "Sounds good, back to your journal. " + ear_route.LEAVE_MARKER}) + "\n")
    body = client.post("/api/ear/reply", json={"secret": ear_route._secret(), **pending}).get_json()
    assert body == {"done": True, "reply": "Sounds good, back to your journal.", "leave": True}
    # House is told the same rule.
    assert ear_route.LEAVE_MARKER in ear_route.HOUSE_FRAME


def test_while_spark_works_the_reply_door_shows_its_steps_outputs_and_edits(client, tmp_path, monkeypatch):
    conv, log, _drained = _spark_chat(tmp_path, monkeypatch)
    with log.open("a") as fh:     # a step from before she spoke: not part of this wait
        fh.write(json.dumps({"type": "assistant", "message": {"id": "m0", "content": [
            {"type": "tool_use", "id": "old", "name": "Read", "input": {"file_path": "/old/thing.py"}}]}}) + "\n")
    pending = client.post("/api/ear/heard", json={"secret": ear_route._secret(), "text": "check the ear page",
                                                  "kind": "spark", "closed_by": "command"}).get_json()["pending"]
    def call(tool_id, name, given):
        return {"type": "assistant", "message": {"id": "m-" + tool_id, "content": [
            {"type": "tool_use", "id": tool_id, "name": name, "input": given}]}}
    def result(tool_id, text, error=False):
        return {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": tool_id, "content": text, "is_error": error}]}}
    with log.open("a") as fh:
        for line in (call("a", "Read", {"file_path": "/opt/x/tools/ear/window.html"}),
                     result("a", "<!doctype html>\n<html>\n<head>\n<title>The ear</title>"),
                     call("b", "Edit", {"file_path": "/opt/x/window.html", "old_string": "font-size: 14px;",
                                        "new_string": "font-size: 16px;\ncolor: green;"}),
                     result("b", "The file was updated."),
                     call("c", "Bash", {"command": "./venv/bin/python3 scripts/peers.py send 2026 \"hi\""})):
            fh.write(json.dumps(line) + "\n")
    body = client.post("/api/ear/reply", json={"secret": ear_route._secret(), **pending}).get_json()
    assert body["done"] is False
    read, edit, message = body["steps"]
    assert (read["words"], read["done"], read["output"]) == (
        "Reading window.html", True, ["<!doctype html>", "<html>", "<head>"]), "a peek at the output, three lines"
    assert edit["words"] == "Editing window.html" and edit["diff"] == [
        {"sign": "-", "text": "font-size: 14px;"}, {"sign": "+", "text": "font-size: 16px;"},
        {"sign": "+", "text": "color: green;"}]
    assert (message["words"], message["done"]) == ("Messaging a session", False), "still running"


def test_empty_text_is_refused_unless_it_is_a_bare_wake_word(client):
    secret = ear_route._secret()
    assert client.post("/api/ear/heard", json={"secret": secret, "text": "  "}).status_code == 400
    resp = client.post("/api/ear/heard", json={"secret": secret, "text": "", "kind": "command"})
    assert resp.status_code == 200 and "didn't catch" in resp.get_json()["reply"]


def test_the_secret_is_made_once_and_kept(client, data_dir):
    first = ear_route._secret()
    assert first == ear_route._secret() and len(first) == 64
    assert (store.DATA_DIR / "ear_secret").read_text().strip() == first


# ---- the listener's spool ---------------------------------------------------

class FakeServer:
    """Stands in for urlopen: offline until told otherwise, then takes
    everything and remembers the order."""
    def __init__(self):
        self.online = False
        self.got = []

    def post(self, payload, timeout=None):
        if not self.online:
            return None
        self.got.append(payload["text"])
        return {"ok": True, "id": "x", "reply": ""}


def test_offline_transcripts_are_spooled_and_replayed_in_order(tmp_path):
    server = FakeServer()
    sender = ear_tool.Sender("https://exo.example", "s3cret", tmp_path)
    sender._post = server.post
    when = datetime(2026, 3, 4, 9, 15)
    for text in ("first", "second"):
        heard = wake.Heard(kind="note", text=text)
        assert sender.send(ear_tool.build_payload(heard, when, "mac", "s3cret")) is None
    spooled = [json.loads(l) for l in (tmp_path / "spool.jsonl").read_text().splitlines()]
    assert [s["text"] for s in spooled] == ["first", "second"]
    assert all("secret" not in s for s in spooled), "the secret never sits on disk in the spool"

    server.online = True
    heard = wake.Heard(kind="note", text="third")
    assert sender.send(ear_tool.build_payload(heard, when, "mac", "s3cret"))["ok"]
    assert server.got == ["first", "second", "third"]
    assert not (tmp_path / "spool.jsonl").exists()


# ---- the LIFX light ---------------------------------------------------------

def test_lifx_packets_read_back_as_what_was_sent():
    target = 0xD073D5001234
    packet = lifx_light.build_packet(lifx_light.SET_COLOR, lifx_light.colour_payload(205, 0.75, 0.7, 3500),
                                     target=target, source=99, sequence=7)
    assert len(packet) == 36 + 13
    parsed = lifx_light.parse_packet(packet)
    assert (parsed["type"], parsed["target"], parsed["source"], parsed["sequence"]) == (102, target, 99, 7)
    assert parsed["size"] == len(packet)
    _reserved, hue, sat, bri, kelvin, fade = __import__("struct").unpack("<BHHHHI", parsed["payload"])
    assert (round(hue / 65535 * 360), sat, bri, kelvin, fade) == (205, 49151, 45874, 3500, 300)


def test_lifx_discovery_broadcast_is_tagged_for_every_bulb():
    packet = lifx_light.build_packet(lifx_light.GET_SERVICE, tagged=True, response_wanted=True)
    frame_flags = int.from_bytes(packet[2:4], "little")
    assert frame_flags & 0xFFF == 1024 and frame_flags & (1 << 12) and frame_flags & (1 << 13)
    assert packet[22] & 1, "a reply is asked for"
    assert lifx_light.parse_label(b"Desk lamp\0\0\0" + b"\0" * 20) == "Desk lamp"
    assert lifx_light.target_to_serial(0xD073D5001234) == "34:12:00:d5:73:d0"


def test_lifx_remembers_the_chosen_bulb_so_later_calls_do_not_search(tmp_path, monkeypatch):
    monkeypatch.setenv("EXO_EAR_HOME", str(tmp_path))
    bulbs = [{"label": "Desk", "ip": "10.0.0.5", "target": 1, "serial": "01:00:00:00:00:00"},
             {"label": "Hall", "ip": "10.0.0.6", "target": 2, "serial": "02:00:00:00:00:00"}]
    searches = []
    monkeypatch.setattr(lifx_light, "discover", lambda timeout=1.5: searches.append(1) or bulbs)
    with pytest.raises(SystemExit):           # two bulbs, no label: must be told which
        lifx_light.choose_bulb(None)
    assert lifx_light.choose_bulb("desk")["ip"] == "10.0.0.5"
    assert lifx_light.choose_bulb("Desk")["ip"] == "10.0.0.5"
    assert len(searches) == 2, "the second call for the same bulb read the cache"


# ---- the draft: when is she done? ------------------------------------------

def test_pauses_join_one_entry_and_send_it_closes_it_with_a_reply_wanted():
    entry = drafting.Draft(timeout_seconds=60)
    assert entry.feed("Today the bread finally rose.", now=10.0) is None
    assert entry.feed("I think it was the warmer kitchen.", now=40.0) is None    # a 30 s pause
    closed = entry.feed("Send it.", now=55.0)
    assert closed.closed_by == "command"
    assert closed.text == "Today the bread finally rose. I think it was the warmer kitchen."
    assert not entry.pending


def test_a_close_phrase_at_the_end_of_a_sentence_is_cut_off_the_entry():
    entry = drafting.Draft()
    closed = entry.feed("and that's about all for today, send it", now=1.0)
    assert (closed.closed_by, closed.text) == ("command", "and that's about all for today")


def test_a_lone_close_word_inside_a_sentence_does_not_close_the_entry():
    entry = drafting.Draft()
    assert entry.feed("and then I was done", now=1.0) is None
    assert entry.pending and entry.text == "and then I was done"
    assert entry.feed("Done.", now=2.0).closed_by == "command"


def test_a_minute_of_quiet_saves_the_entry_without_asking_for_a_reply():
    entry = drafting.Draft(timeout_seconds=60)
    entry.feed("Remember to call about the lease.", now=100.0)
    assert entry.tick(159.0) is None
    closed = entry.tick(160.0)
    assert (closed.closed_by, closed.text) == ("silence", "Remember to call about the lease.")
    assert entry.tick(300.0) is None, "nothing pending, nothing to close"


def test_send_it_with_nothing_drafted_closes_empty():
    closed = drafting.Draft().feed("send it", now=1.0)
    assert closed.closed_by == "command" and closed.text == ""


def test_her_edit_replaces_what_she_saw_and_speech_heard_since_stays_after_it():
    entry = drafting.Draft(timeout_seconds=60)
    entry.feed("Today the bred finaly rose.", now=1.0)
    entry.feed("It was the warmer kitchen.", now=5.0)
    seen = entry.parts                                  # what was in the box when she started typing
    entry.feed("And the starter was older.", now=8.0)   # heard while she typed
    entry.edit("Today the bread finally rose. It was the warm kitchen.", seen, now=9.0)
    assert entry.text == "Today the bread finally rose. It was the warm kitchen. And the starter was older."
    entry.edit("Today the bread finally rose. It was the warm kitchen. send it", entry.parts, now=10.0)
    assert entry.pending, "typed words are taken as written, never as a close phrase"
    closed = entry.close_now(11.0)
    assert closed.text.endswith("warm kitchen. send it")
    assert closed.spoken == "Today the bred finaly rose. It was the warmer kitchen. And the starter was older."
    assert entry.feed("Next one.", now=20.0) is None and entry.close_now(21.0).spoken is None, \
        "an entry she never touched has nothing extra to remember"


def test_while_she_is_in_the_box_the_quiet_minute_does_not_save_it():
    entry = drafting.Draft(timeout_seconds=60)
    entry.feed("Thinking about this one.", now=0.0)
    entry.touch(45.0)
    assert entry.tick(100.0) is None
    assert entry.tick(105.0).closed_by == "silence", "once the holds stop, the minute runs again"


def test_deleting_every_word_empties_the_draft():
    entry = drafting.Draft()
    entry.feed("Never mind.", now=0.0)
    entry.edit("", entry.parts, now=1.0)
    assert not entry.pending and entry.close_now(2.0) is None


# ---- the ear end to end, with fakes for the mic, whisper, server and voice --

class FakeSender:
    def __init__(self):
        self.sent = []
        self.kept = []          # whether each send would be spooled if the server were away

    def send(self, payload, timeout=None, keep=True):
        self.sent.append((payload, timeout))
        self.kept.append(keep)
        if payload["kind"] in ("house", "spark"):       # a mode's fairy: answered later, never a card
            kind = payload["kind"]
            return {"ok": True, "id": None, "kind": kind, "reply": "",
                    "pending": {"conv": f"{kind}-conv", "offset": 0, "card": None, "kind": kind}}
        return {"ok": True, "id": "x", "reply": "I heard the bread rose." if payload.get("closed_by") == "command"
                or payload["kind"] == "command" else ""}


class FakeSay:
    def __init__(self):
        self.said = []
        self.alive = False

    def __call__(self, text, voice=None, rate=None):
        self.said.append(text)
        self.voice = voice
        self.rate = rate
        self.alive = True
        return self

    def poll(self):
        return None if self.alive else 0


class FakePlayer:
    """Stands in for afplay: remembers each file played; `playing` is the
    last one, still going until `.alive = False`."""
    def __init__(self):
        self.played = []
        self.alive = False

    def __call__(self, path):
        self.played.append(pathlib.Path(path))
        if pathlib.Path(path).parent.name != "sounds":
            self.alive = True             # a cue is never waited on; only a voice is
        return self

    @property
    def cues(self):
        """The names of the ear's sounds played so far, in order."""
        return [p.stem.split("-v")[0] for p in self.played if p.parent.name == "sounds"]

    @property
    def voices(self):
        return [p for p in self.played if p.parent.name != "sounds"]

    def poll(self):
        return None if self.alive else 0


@pytest.fixture
def ear(tmp_path, monkeypatch):
    monkeypatch.setattr(ear_tool, "Transcriber", lambda model, language: None)
    # The Exocortex app's folder is the test's own, with no key in it, so a
    # page is never sent into a real app running on this machine.
    monkeypatch.setenv("EXO_DESKTOP_HOME", str(tmp_path / "exo-desktop"))
    monkeypatch.setattr(ear_tool, "_installed_desktop_app", lambda: None)
    say = FakeSay()
    monkeypatch.setattr(ear_tool, "_say", say)
    # No `say` program, whatever machine this is: on a Mac the real one would
    # make sound files, and these tests are about when nothing can.
    real_which = ear_tool.shutil.which
    monkeypatch.setattr(ear_tool.shutil, "which", lambda name: None if name == "say" else real_which(name))
    args = __import__("argparse").Namespace(
        light=None, model="small", language="en", dry_run=False, url="https://exo", secret="s",
        draft_timeout=60.0, close_phrase=[], device_name="kitchen-mac", speak=True, voice=None,
    )
    player = FakePlayer()
    monkeypatch.setattr(ear_tool, "_play_file", player)
    monkeypatch.setattr(ear_tool, "_play_stream", lambda rate: None)     # no live player: the whole file is played
    ear = ear_tool.Ear(args, tmp_path)
    ear.sender = FakeSender()
    ear.say = say
    ear.player = player
    return ear


def test_the_ear_drops_whisper_talking_to_itself_but_never_a_real_sentence():
    """Whisper was trained largely on subtitles, so a quiet room decodes to the
    way a video ends, and a cough comes back honestly transcribed as one. About
    a third of everything saved on the listening Mac was this.

    The rule has to be one-sided, and that is what this pins down. A cough left
    in the journal is noise she can see and delete; a real thought dropped is
    gone and she would never know it had been there. So nothing is dropped
    unless the WHOLE of it says nothing — every sentence filler or a known
    sign-off, or one short sentence on a loop. The second list is the one that
    matters: every entry there contains sign-off words and must survive."""
    for nothing in [
        "Thank you.", "thanks for watching",
        "Thanks for watching. I will see you next time.",
        "Well, that's it for today. Thanks for watching. I will see you next time.",
        "Cough, cough, cough.", "Cough, cough, cough, cough!", "I Cough, cough, cough.",
        "Oh", "I", "Yeah ah",
        "Bye. Bye. Bye. Bye. Bye.",
        "So, thank you and we'll see you next time. Bye. Bye. Bye. Bye.",
        "Thank you. OK. Thanks so much. Thanks for listening. Thank you. OK. Bye. Bye. Bye.",
        "", "   ", "...",
    ]:
        assert not ear_tool.worth_keeping(nothing), f"should have been dropped: {nothing!r}"

    for real in [
        "Today the bread finally rose.",
        "Can you hear me?",
        "Thank you for sorting the lease out, that was a weight off.",
        "I coughed all night and I think I should see someone about it.",
        "Remind me to call the plumber. Bye.",
        "That's it for today - I finished the deck and sent it on.",
        "Bye for now, I'll write more tomorrow.",
        "Yeah, I think that's the right call.",
    ]:
        assert ear_tool.worth_keeping(real), f"should have been kept: {real!r}"


def test_an_entry_keeps_the_sound_of_itself_and_no_more(ear):
    """The transcript is a guess and the recording isn't, so each finished
    entry keeps the sound of the utterances that went into it. The trap this
    closes: a command spoken in between ("hey exo, what time is it") is not
    part of any entry, so its sound must not be left behind and filed with
    whatever she says next."""
    ear.args.keep_audio = True
    quiet, loud = [0.2] * 1600, [0.9] * 1600      # a tenth of a second each

    ear.handle_utterance("Today the bread finally rose.", now=10.0, samples=quiet)
    assert len(ear._entry_audio) == 1
    ear.handle_utterance("Hey exo, what time is it", now=12.0, samples=loud)
    assert len(ear._entry_audio) == 1, "a command is not part of the entry, nor is its sound"
    ear.handle_utterance("It was the warmer kitchen. send it", now=14.0, samples=quiet)

    entry = [json.loads(line) for line in ear.heard_log.read_text().splitlines()][-1]
    assert entry["text"] == "Today the bread finally rose. It was the warmer kitchen."
    kept = ear.home / entry["audio"]
    assert kept.exists() and kept.stat().st_size > 0, "the sound is written where the entry says"
    assert ear._entry_audio == [], "let go with the entry, so it never follows the next one"

    # switched off, nothing is written and the entry says nothing about sound
    ear.args.keep_audio = False
    ear.handle_utterance("A second thought. send it", now=30.0, samples=quiet)
    later = [json.loads(line) for line in ear.heard_log.read_text().splitlines()][-1]
    assert later["text"] == "A second thought." and "audio" not in later


def test_an_entry_sent_on_purpose_that_the_server_answers_itself_is_shown_not_spoken(ear):
    # The server answers at once only when the Keeper can't take it ("Saved.
    # The Keeper is busy…"): that is the ear's own news, so a sound and words
    # on the page, never a voice — and the ear never goes deaf for it.
    ear.handle_utterance("Today the bread finally rose.", now=10.0)
    assert ear.sender.sent == [] and ear.light.state == None and ear.idle_state() == "drafting"
    ear.handle_utterance("send it", now=20.0)
    payload, timeout = ear.sender.sent[0]
    assert payload["closed_by"] == "command" and payload["text"] == "Today the bread finally rose."
    assert timeout == ear.REPLY_TIMEOUT, "a reply means a model call: wait for it"
    assert ear.say.said == [] and not ear.is_speaking()
    assert ear.light.state == "sent"
    assert ear.player.cues == ["thinking", "sent", "notice"]
    assert json.loads((ear.heard_log).read_text())["closed_by"] == "command"


def test_while_the_keeper_thinks_the_ear_keeps_asking_then_speaks_the_reply(ear):
    answers = iter([None, {"done": False}, {"done": True, "reply": "The kitchen was kind today."}])
    polled = []
    shown_while_waiting = []

    def poll(pending, device):
        # what the listening loop would paint on its next frame, mid-wait
        shown_while_waiting.append(ear.idle_state())
        polled.append((pending, device))
        return next(answers)

    ear.sender.poll_reply = poll
    clock = iter(range(0, 1000, 2))
    ear.await_reply({"conv": "c", "offset": 5, "card": "k"}, sleep=lambda s: None, clock=lambda: next(clock))
    assert len(polled) == 3 and polled[0] == ({"conv": "c", "offset": 5, "card": "k"}, "kitchen-mac")
    assert ear.say.said == ["The kitchen was kind today."]
    assert ear.light.state == "sent"
    assert shown_while_waiting == ["thinking"] * 3, "the wait must stay visible, not fall back to listening"
    assert ear.idle_state() == "listening", "and it clears once the Keeper has answered"


def test_if_the_keeper_takes_too_long_the_ear_says_so_and_moves_on(ear):
    ear.sender.poll_reply = lambda pending, device: {"done": False}
    clock = iter(range(0, 100000, 50))
    ear.await_reply({"conv": "c", "offset": 5, "card": "k"}, sleep=lambda s: None, clock=lambda: next(clock))
    assert ear.say.said == [] and ear.player.cues[-1] == "notice", "the ear's own news is a sound, not a voice"


def test_an_entry_closed_by_silence_is_saved_quietly_with_its_own_colour(ear):
    ear.handle_utterance("Remember to call about the lease.", now=10.0)
    ear.tick(69.0)
    assert ear.sender.sent == []
    ear.tick(70.0)
    payload, timeout = ear.sender.sent[0]
    assert payload["closed_by"] == "silence" and timeout is None
    assert ear.say.said == [], "no voice after a silent save"
    assert ear.light.state == "saved"


def test_a_hey_exo_command_is_answered_at_once_without_touching_the_draft(ear):
    ear.handle_utterance("First thought of the morning.", now=10.0)
    ear.handle_utterance("Hey exo, what time is it", now=12.0)
    payload, _ = ear.sender.sent[0]
    assert payload["kind"] == "command" and payload["text"] == "what time is it"
    assert ear.say.said == [] and ear.player.cues == ["sent"], "the ear bot's answer is the sent sound and words"
    assert ear.draft.pending and ear.draft.text == "First thought of the morning."


# ---- talking to the house ----------------------------------------------------

def until(condition, seconds=3.0):
    """Wait for something a reply's own thread does (await_reply runs off
    the listening loop, as it does for real)."""
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "it never happened"
        time.sleep(0.01)


def house_answers(ear, *replies):
    ear.POLL_SECONDS = 0
    answers = iter(replies)
    ear.sender.poll_reply = lambda pending, device: {"done": True, "reply": next(answers)}


def test_hi_house_gathers_words_until_send_it_then_listens_for_more_and_never_touches_the_journal(windowed):
    ear = windowed
    house_answers(ear, "Dimmed it, and warm.", "The living room's off.")
    ear.handle_utterance("A thought for the journal first.", now=1.0)
    ear.handle_utterance("Hi house, dim the lamp", now=5.0)
    assert ear.player.cues == ["house"] and ear.idle_state() == "house"
    picture = ear.look()
    assert picture["mode"]["label"] == "House" and picture["mode"]["open"]
    assert picture["draft"]["text"] == "dim the lamp", "the box is the house entry now"

    # Pauses are fine; nothing goes until "send it".
    ear.handle_utterance("and make it warm.", now=9.0)
    assert ear.sender.sent == []
    ear.handle_utterance("send it", now=11.0)
    (payload, timeout), = ear.sender.sent
    assert (payload["kind"], payload["text"], payload["closed_by"]) == ("house", "dim the lamp and make it warm.", "command")
    assert ear.sender.kept == [False], "a house request is never sent later from the spool"
    until(lambda: ear.say.said == ["Dimmed it, and warm."])
    assert ear.say.voice == "Moira", "House's Mac voice is its own, not the Keeper's"
    assert ear.look()["speaking"]["speaker"] == "house"

    # While House talks the follow-up hasn't started, and what she says is
    # for the journal; once it ends, she can just talk: no wake phrase, and
    # it is the house's again.
    ear.tick(14.0)
    assert ear.follow_up_until is None
    ear.handle_utterance("The fish look happy.", now=14.5)
    assert ear.draft.text == "A thought for the journal first. The fish look happy."
    assert len(ear.sender.sent) == 1
    ear.say.alive = False
    ear.tick(15.0)
    assert ear.follow_up_until == 35.0 and ear.look()["mode"]["listening_until"]
    ear.handle_utterance("Now turn off the living room.", now=25.0)
    ear.handle_utterance("send it", now=27.0)
    assert [p["kind"] for p, _ in ear.sender.sent] == ["house", "house"]
    assert ear.sender.sent[1][0]["text"] == "Now turn off the living room."
    until(lambda: len(ear.say.said) == 2)

    # Twenty seconds of quiet after that reply, and she is journaling again.
    ear.say.alive = False
    ear.tick(30.0)
    ear.tick(49.0)
    assert ear.mode is not None
    ear.tick(50.0)
    assert ear.mode is None and ear.look()["mode"] is None and ear.idle_state() == "drafting"
    ear.handle_utterance("Back to my day.", now=52.0)
    assert ear.draft.text == "A thought for the journal first. The fish look happy. Back to my day."
    assert len(ear.sender.sent) == 2, "the journal entry waits for its own send it"
    entries = [e for e in ear.look()["entries"] if e["kind"] == "house"]
    assert [e["reply"] for e in entries] == ["Dimmed it, and warm.", "The living room's off."]


def test_a_house_entry_left_in_silence_is_kept_here_but_never_sent(ear):
    ear.handle_utterance("Hello house, turn on the", now=5.0)
    ear.tick(64.0)
    assert ear.mode is not None
    ear.tick(65.0)
    assert ear.sender.sent == [], "lights must not change unasked"
    assert ear.mode is None and ear.player.cues == ["house", "notice"]
    logged = json.loads(ear.heard_log.read_text())
    assert (logged["kind"], logged["text"], logged["dropped"], logged["sent"]) == ("house", "turn on the", True, False)
    ear.handle_utterance("I had a long walk.", now=70.0)
    assert ear.draft.text == "I had a long walk.", "and the ear is journaling again"
    (shown,) = ear_tool.earlier_entries(ear.heard_log, ear.home / "spool.jsonl")
    assert (shown["kind"], shown["status"]) == ("house", "dropped"), "a restart says it was never sent"


def test_thanks_house_ends_the_conversation_at_once(ear):
    house_answers(ear, "Done.")
    ear.handle_utterance("Hi house. Lights off. Send it.", now=5.0)
    until(lambda: ear.say.said == ["Done."])
    ear.say.alive = False
    ear.tick(8.0)
    assert ear.follow_up_until == 28.0
    ear.handle_utterance("Thanks, house.", now=9.0)
    assert ear.mode is None and len(ear.sender.sent) == 1
    ear.handle_utterance("Hi, how's it going in here?", now=11.0)
    assert ear.draft.text == "Hi, how's it going in here?"


# ---- coding mode: talking to Spark ---------------------------------------------

def test_hey_spark_keeps_the_whole_hour_for_spark_until_she_says_back_to_journaling(windowed):
    ear = windowed
    house_answers(ear, "Passed it on to the phone session.", "Added that too.")
    ear.handle_utterance("Something for the journal first.", now=1.0)
    ear.handle_utterance("Hey Spark, the phone chip is too small", now=5.0)
    assert ear.player.cues == ["spark"] and ear.idle_state() == "spark"
    assert ear.look()["mode"]["kind"] == "spark"
    ear.handle_utterance("send it", now=8.0)
    (payload, _), = ear.sender.sent
    assert (payload["kind"], payload["text"], payload["closed_by"]) == ("spark", "the phone chip is too small", "command")
    assert ear.sender.kept == [False], "never spooled for later"

    # Talking while Spark is still answering is for Spark, not the journal.
    ear.handle_utterance("And make the label bigger too.", now=8.5)
    assert ear.draft.text == "Something for the journal first."
    ear.handle_utterance("send it", now=9.0)
    assert [p["text"] for p, _ in ear.sender.sent][1] == "And make the label bigger too."
    # The second answer, if it comes while the first still plays, waits its
    # turn and is read after five quiet seconds.
    until(lambda: len(ear.say.said) == 2 or (ear.say.said and ear._held))
    if ear._held:
        ear.say.alive = False
        ear.tick(14.5)
    # (The fake server hands its two answers to whichever wait asks first.)
    assert sorted(ear.say.said) == ["Added that too.", "Passed it on to the phone session."]
    assert ear.say.voice == "Karen", "Spark's Mac voice is its own"
    assert ear.look()["speaking"]["speaker"] == "spark"

    # The hour starts when the reply has played, and runs out only after a
    # whole hour of quiet.
    ear.say.alive = False
    ear.tick(15.0)
    assert ear.follow_up_until == 15.0 + 3600
    ear.tick(15.0 + 3599)
    assert ear.mode is not None
    ear.handle_utterance("Back to journaling.", now=15.0 + 3599.5)
    assert ear.mode is None and ear.look()["mode"] is None
    # The journal entry she had open underneath was saved quietly after its
    # own minute, as always: it is in the journal, and nothing of Spark's is.
    assert [(p["kind"], p["closed_by"]) for p, _ in ear.sender.sent] == [
        ("spark", "command"), ("spark", "command"), ("note", "silence")]
    assert ear.sender.sent[2][0]["text"] == "Something for the journal first."
    ear.handle_utterance("Back to my day.", now=3700.0)
    assert ear.draft.text == "Back to my day.", "and she is journaling again"


def test_a_spark_entry_left_in_quiet_still_goes_and_its_reply_is_shown_not_spoken(windowed):
    ear = windowed
    house_answers(ear, "Want me to file that as an idea?")
    ear.handle_utterance("Hey spark, maybe the ear should", now=5.0)
    ear.tick(65.0)
    (payload, _), = ear.sender.sent
    assert (payload["kind"], payload["text"], payload["closed_by"]) == ("spark", "maybe the ear should", "silence")
    until(lambda: ear.look()["speaking"] and ear.look()["speaking"]["text"] == "Want me to file that as an idea?")
    assert ear.say.said == [] and ear.look()["speaking"]["aloud"] is False
    assert ear.mode is not None, "still Spark's hour"


def test_waking_spark_and_saying_nothing_still_leaves_its_hour_open(ear):
    ear.handle_utterance("Hey Spark.", now=5.0)
    ear.tick(66.0)
    assert ear.mode is not None and ear.follow_up_until == 5.0 + 3600
    ear.tick(5.0 + 3600)
    assert ear.mode is None


def test_back_to_journal_said_plainly_ends_any_mode_even_the_house(ear):
    ear.handle_utterance("Hi house, dim the lamp", now=5.0)
    ear.handle_utterance("Back to journal.", now=7.0)
    assert ear.mode is None and ear.sender.sent == []
    ear.handle_utterance("Hey Spark, look at this", now=9.0)
    ear.handle_utterance("Take me back to the journal, please.", now=10.0)
    assert ear.mode is None
    ear.handle_utterance("I went back to my journal yesterday.", now=12.0)
    assert ear.draft.text == "I went back to my journal yesterday.", "only the whole sentence is an exit"


def test_a_fairy_that_hears_she_wants_the_journal_back_switches_the_ear_once_it_has_spoken(ear):
    ear.POLL_SECONDS = 0
    ear.sender.poll_reply = lambda pending, device: {"done": True, "reply": "Sure, back to your journal.", "leave": True}
    ear.handle_utterance("Hey Spark, okay I'm done with code stuff, send it", now=5.0)
    until(lambda: ear.say.said == ["Sure, back to your journal."])
    ear.tick(6.0)
    assert ear.mode is not None, "not while the goodbye is still playing"
    ear.say.alive = False
    ear.tick(7.0)
    assert ear.mode is None


def test_talking_over_spark_holds_its_reply_until_five_quiet_seconds_then_sends_her_words_and_reads_it(windowed):
    ear = windowed
    ear.POLL_SECONDS = 0
    gate = threading.Event()
    replies = iter(["Passed the chip on.", "Bigger label, noted."])
    def poll(pending, device):
        gate.wait(3)
        return {"done": True, "reply": next(replies)}
    ear.sender.poll_reply = poll
    ear.handle_utterance("Hey Spark, the chip is too small, send it", now=5.0)
    ear.handle_utterance("and while you're at it", now=6.0)     # talking over the wait
    gate.set()
    until(lambda: ear._held)
    # The words are on the page at once; the voice waits for her.
    assert ear.say.said == []
    assert [e["reply"] for e in ear.look()["entries"] if e["kind"] == "spark"][0] == "Passed the chip on."
    ear.handle_utterance("make the label bigger.", now=8.0)
    ear.tick(12.9)
    assert ear.say.said == [] and len(ear.sender.sent) == 1, "not yet five quiet seconds"
    ear.tick(13.0)
    # Five quiet seconds: what she said over it goes, then the reply is read.
    assert [p["text"] for p, _ in ear.sender.sent][1] == "and while you're at it make the label bigger."
    assert ear.say.said == ["Passed the chip on."]
    # The answer to her new words comes after, in turn, once the first has played.
    until(lambda: ear._held)
    ear.say.alive = False
    ear.tick(14.0)
    assert ear.say.said == ["Passed the chip on.", "Bigger label, noted."]


def test_what_spark_is_doing_rolls_on_the_page_while_she_waits_and_clears_with_the_reply(windowed):
    ear = windowed
    ear.POLL_SECONDS = 0
    answers = iter([
        {"done": False, "steps": [{"words": "Reading ear.py", "done": False}]},
        {"done": False, "steps": [{"words": "Reading ear.py", "done": False}]},
        {"done": False, "steps": [{"words": "Reading ear.py", "done": True}, {"words": "Messaging a session", "done": False}]},
        {"done": True, "reply": "Passed it on."},
    ])
    seen = []
    def poll(pending, device):
        entry = next(e for e in ear.look()["entries"] if e["kind"] == "spark")
        seen.append([step["words"] for step in entry.get("steps") or []])
        return next(answers)
    ear.sender.poll_reply = poll
    ear.handle_utterance("Hey Spark, tell the ear session the chip is small, send it", now=5.0)
    until(lambda: ear.say.said == ["Passed it on."])
    assert seen[2] == ["Reading ear.py"] and seen[3] == ["Reading ear.py", "Messaging a session"]
    entry = next(e for e in ear.look()["entries"] if e["kind"] == "spark")
    assert entry["steps"] == [] and entry["reply"] == "Passed it on."


def test_a_soft_breath_plays_while_a_reply_is_on_its_way_and_stops_when_it_comes(ear):
    ear.awaiting = 1
    for second in range(0, 20):
        ear.maybe_breathe(float(second))
    assert ear.player.cues.count("breath") == 3, "at 3 s, then every 7 s"
    ear.light.set("hearing")
    ear.maybe_breathe(30.0)
    assert ear.player.cues.count("breath") == 3, "never while she is talking"
    ear.awaiting = 0
    ear.light.set("listening")
    for second in range(31, 60):
        ear.maybe_breathe(float(second))
    assert ear.player.cues.count("breath") == 3, "and never once nothing is awaited"


def test_houses_reply_asks_for_its_own_designed_voice_and_falls_back_to_a_mac_voice_saying_why(
        windowed, voice_server, capsys):
    ear = windowed
    ear.voice.server_url = voice_server.url
    # No house voice designed: the server refuses, and House speaks in its Mac voice.
    house_answers(ear, "The lamp is on.")
    ear.await_reply({"conv": "h", "offset": 0, "card": None}, sleep=lambda s: None,
                    clock=iter(range(0, 1000)).__next__, speaker="house")
    out = capsys.readouterr().out
    assert "house voice: the voice server answered 404; using the Mac voice instead" in out
    assert ear.say.said == ["The lamp is on."] and ear.say.voice == "Moira" and voice_server.made == []

    # Designed: the same server, the house's own clip.
    ear.say.alive = False
    house_voice = []
    speaker = voice_server.speaker
    speaker.add("house", lambda text: house_voice.append(text) or (tone(1.0), 16000))
    house_answers(ear, "Both off.")
    ear.await_reply({"conv": "h", "offset": 0, "card": None}, sleep=lambda s: None,
                    clock=iter(range(0, 1000)).__next__, speaker="house")
    assert house_voice == ["Both off."] and voice_server.made == [], "the Keeper's clip is not used for House"
    assert ear.look()["speaking"]["voice"] == "house"


# ---- the window: what the page is told, read back through its own doors ------

@pytest.fixture
def windowed(ear):
    """The ear with a real window server on a free port; `look()` reads the
    picture the way the page and the pop-up do, over HTTP."""
    ear.window = ear_window.Window(ear.actions.put, port=0, device="kitchen-mac")
    ear.popup = object()        # stands in for the pop-up process, so no browser is opened

    def look(door="/state", key=None, method="GET", body=None):
        address = ear.window.url.replace("/?k=", f"{door}?k=").replace(ear.window.key, key or ear.window.key)
        data = (body if isinstance(body, bytes) else json.dumps(body).encode()) if body is not None \
            else (b"" if method == "POST" else None)
        request = urllib.request.Request(address, method=method, data=data,
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode())

    ear.look = look
    yield ear
    ear.window.close()


def test_the_window_shows_words_as_not_sent_until_the_entry_is_in_the_journal(windowed):
    ear = windowed
    ear.handle_utterance("Today the bread finally rose.", now=10.0)
    ear.handle_utterance("It was the warmer kitchen.", now=14.0)
    picture = ear.look()
    assert picture["draft"]["text"] == "Today the bread finally rose. It was the warmer kitchen."
    assert picture["draft"]["saves_at"] > time.time(), "the page counts down to the quiet save"
    assert picture["entries"] == [], "nothing is claimed as sent while it is still a draft"

    ear.handle_utterance("send it", now=20.0)
    picture = ear.look()
    assert (picture["draft"]["text"], picture["draft"]["saves_at"]) == ("", None)
    (entry,) = picture["entries"]
    assert (entry["status"], entry["card"], entry["closed_by"]) == ("sent", "x", "command")
    assert entry["reply"] == "I heard the bread rose." and picture["state"] == "sent"


def test_the_window_says_so_when_an_entry_is_only_kept_on_this_machine(windowed, tmp_path):
    ear = windowed
    ear.sender.spool = tmp_path / "spool.jsonl"
    took = ear.sender.send
    ear.sender.send = lambda payload, timeout=None: ear.sender.spool.write_text("kept\n") and None
    ear.handle_utterance("The server is asleep.", now=1.0)
    ear.tick(100.0)                                   # a minute of quiet closes it
    assert [e["status"] for e in ear.look()["entries"]] == ["waiting"]
    assert ear.look()["state"] == "offline"

    def back(payload, timeout=None):                  # the server is back; the spool drains first
        ear.sender.spool.unlink()
        return took(payload, timeout)
    ear.sender.send = back
    ear.handle_utterance("And now it's awake.", now=200.0)
    ear.tick(300.0)
    assert [e["status"] for e in ear.look()["entries"]] == ["sent", "sent"], "the kept one went through too"


def test_the_window_follows_the_keeper_from_thinking_to_its_reply(windowed):
    ear = windowed
    shown = ear.window.add_entry(kind="note", text="A long thought.", closed_by="command")
    ear.window.update_entry(shown, status="sent", awaiting=True)
    answers = iter([{"done": False}, {"done": True, "reply": "The kitchen was kind today."}])
    seen = []

    def poll(pending, device):
        seen.append(ear.look()["entries"][0]["awaiting"])
        return next(answers)
    ear.sender.poll_reply = poll
    clock = iter(range(0, 1000, 2))
    ear.await_reply({"conv": "c", "offset": 5, "card": "k"}, sleep=lambda s: None, clock=lambda: next(clock), shown=shown)
    (entry,) = ear.look()["entries"]
    assert seen == [True, True] and entry["awaiting"] is False
    assert entry["reply"] == "The kitchen was kind today."


def test_the_send_and_pause_buttons_do_what_saying_it_does(windowed, tmp_path):
    ear = windowed
    paused_flag = tmp_path / "paused"
    ear.handle_utterance("Sent by a tap, not a phrase.", now=5.0)
    assert ear.look("/do/send", method="POST") == {"ok": True}
    assert ear.sender.sent == [], "the button only asks; the listening loop does it"
    ear.do_actions(6.0, paused_flag)
    payload, _timeout = ear.sender.sent[0]
    assert (payload["text"], payload["closed_by"]) == ("Sent by a tap, not a phrase.", "command")
    ear.look("/do/pause", method="POST")
    ear.do_actions(7.0, paused_flag)
    assert paused_flag.exists()
    ear.look("/do/resume", method="POST")
    ear.do_actions(8.0, paused_flag)
    assert not paused_flag.exists()


def test_with_reading_aloud_off_the_reply_plays_on_screen_only_and_the_ear_keeps_listening(windowed, tmp_path):
    ear = windowed
    ear.look("/do/aloud-off", method="POST")
    ear.do_actions(1.0, tmp_path / "paused")
    assert ear.look()["aloud"] is False
    ear.handle_utterance("A quiet thought.", now=2.0)
    ear.handle_utterance("send it", now=3.0)
    assert ear.say.said == [] and not ear.is_speaking(), "nothing said, so nothing to be deaf to"
    assert ear.player.played == [], "the switch silences the sounds too"
    speaking = ear.look()["speaking"]
    (entry,) = ear.look()["entries"]
    assert (speaking["text"], speaking["n"], speaking["aloud"]) == ("I heard the bread rose.", entry["n"], False)
    assert speaking["words_per_minute"] == ear_tool.DEFAULT_SPEECH_RATE and speaking["started_at"] <= time.time()

    again = ear_tool.Ear(ear.args, tmp_path)          # the ear restarts: the switch is still off
    assert not again.aloud()
    ear.look("/do/aloud-on", method="POST")
    ear.do_actions(4.0, tmp_path / "paused")
    keeper_answers(ear, "I heard the bread rose.")
    assert ear.say.said == ["I heard the bread rose."] and ear.say.rate == ear_tool.DEFAULT_SPEECH_RATE
    assert ear.look()["speaking"]["aloud"] is True and ear.is_speaking()


def test_the_voice_is_asked_for_the_same_pace_the_words_play_at(monkeypatch):
    started = []
    monkeypatch.setattr(ear_tool.shutil, "which", lambda name: "/usr/bin/say")
    monkeypatch.setattr(ear_tool.subprocess, "Popen", lambda command, **kw: started.append(command))
    ear_tool._say("Hello there.", voice="Ava", rate=170)
    assert started == [["say", "-r", "170", "-v", "Ava", "Hello there."]]


def test_the_window_refuses_anyone_without_its_key(windowed):
    for door, method in (("/state", "GET"), ("/", "GET"), ("/events", "GET"), ("/do/send", "POST")):
        with pytest.raises(urllib.error.HTTPError) as refused:
            windowed.look(door, key="not-the-key", method=method)
        assert refused.value.code == 403
    with pytest.raises(urllib.error.HTTPError) as refused:
        windowed.look("/do/edit", key="not-the-key", method="POST", body={"text": "planted", "seen": 9})
    assert refused.value.code == 403
    for bad in (b"{not json", b"[1, 2]", b"x" * (ear_window.BODY_LIMIT + 1)):
        with pytest.raises(urllib.error.HTTPError) as refused:
            windowed.look("/do/edit", method="POST", body=bad)
        assert refused.value.code == 400
    assert windowed.actions.empty(), "a refused button press never reaches the ear"


def test_typing_in_the_window_changes_the_draft_and_send_sends_exactly_her_words(windowed):
    ear = windowed
    paused_flag = ear.heard_log.parent / "paused"
    ear.handle_utterance("Today the bred finaly rose.", now=1.0)
    seen = ear.look()["draft"]["parts"]
    ear.look("/do/edit", method="POST", body={"text": "Today the bread finally rose.", "seen": seen, "id": "e1"})
    assert ear.look()["draft"]["text"] == "Today the bred finaly rose.", "the page only asks; the loop does it"
    ear.handle_utterance("It was the warmer kitchen.", now=2.0)     # speech lands before the loop gets to the edit
    ear.do_actions(3.0, paused_flag)
    assert ear.look()["draft"]["text"] == "Today the bread finally rose. It was the warmer kitchen."
    assert ear.look()["draft"]["edit_id"] == "e1", "the page can tell its edit is in this picture"

    ear.look("/do/hold", method="POST")
    ear.do_actions(50.0, paused_flag)
    ear.tick(100.0)
    assert ear.sender.sent == [], "she is in the box: the quiet minute waits"

    words = "Today the bread finally rose. It was the warm kitchen."
    ear.look("/do/send", method="POST", body={"text": words, "seen": ear.look()["draft"]["parts"]})
    ear.do_actions(101.0, paused_flag)
    payload, _timeout = ear.sender.sent[0]
    assert (payload["text"], payload["closed_by"]) == (words, "command")
    logged = json.loads(ear.heard_log.read_text())
    assert logged["text"] == words and logged["spoken"] == "Today the bred finaly rose. It was the warmer kitchen."


def test_an_open_page_is_sent_the_picture_at_once_and_again_on_every_change(windowed):
    ear = windowed
    stream = urllib.request.urlopen(ear.window.url.replace("/?k=", "/events?k="), timeout=5)

    def next_picture():
        while True:
            line = stream.readline().decode()
            if line.startswith("data: "):
                return json.loads(line[6:])
    try:
        assert next_picture()["draft"]["text"] == ""
        assert ear.window.watched()
        ear.handle_utterance("Live, as I say it.", now=1.0)
        assert next_picture()["draft"]["text"] == "Live, as I say it."
    finally:
        stream.close()


# ---- live words: the rough transcript shown while she is still talking ------

def test_live_words_only_show_what_two_passes_in_a_row_agree_on():
    # what Whisper really does on a growing utterance: the tail keeps changing
    passes = ["Today the", "Today the bred", "Today, the bread final", "today the bread finally rose",
              "Today the bread finally rose in the"]
    shown, previous = [], []
    for text in passes:
        current = text.split()
        shown.append(" ".join(ear_tool.settled_words(previous, current)))
        previous = current
    assert shown == ["", "Today the", "Today, the", "today the bread", "Today the bread finally rose"]
    assert all(later.lower().replace(",", "").startswith(earlier.lower().replace(",", ""))
               for earlier, later in zip(shown, shown[1:])), "settled words never jump backwards here"


class FakeLiveTranscriber:
    """Answers each pass with the next partial; blocks while `gate` is shut."""
    def __init__(self, partials):
        self.partials = iter(partials)
        self.gate = __import__("threading").Event()
        self.gate.set()

    def transcribe(self, samples):
        self.gate.wait(5)
        return next(self.partials)


def test_live_words_appear_while_she_talks_and_give_way_to_the_final_words(windowed):
    ear = windowed
    fake = FakeLiveTranscriber(["Today the", "Today the bread", "Today the bread finally"])
    ear.live = ear_tool.LiveWords(fake, ear._show_live, start=False)
    cutter = segmenter.Segmenter(threshold=0.05)
    clock = 0.0
    for frame in voice(30):                       # ~0.9 s of talking
        cutter.feed(frame)
        clock += 0.03
        ear.hear_live(cutter, clock)
    for _ in range(3):
        ear.live.step(block=False)
        for frame in voice(30):
            cutter.feed(frame)
            clock += 0.03
            ear.hear_live(cutter, clock)
    assert ear.look()["draft"]["live"] == "Today the bread"
    ear.handle_utterance("Today the bread finally rose.", now=clock)    # the pause: the big model's words
    draft = ear.look()["draft"]
    assert (draft["text"], draft["live"]) == ("Today the bread finally rose.", "")


def test_the_listening_loop_never_waits_for_the_live_words(windowed):
    ear = windowed
    fake = FakeLiveTranscriber(["slow words", "slow words here"])
    fake.gate.clear()                                # the live pass is stuck
    ear.live = ear_tool.LiveWords(fake, ear._show_live)
    cutter = segmenter.Segmenter(threshold=0.05)
    started = time.monotonic()
    for i, frame in enumerate(voice(200)):           # 6 s of talking, offered every frame
        cutter.feed(frame)
        ear.hear_live(cutter, i * 0.03)
    assert time.monotonic() - started < 2.0, "200 frames went by while a live pass was stuck"
    ear.live.finish()                                # the utterance ended before the pass came back
    fake.gate.set()
    time.sleep(0.2)
    assert ear.look()["draft"]["live"] == "", "a late pass for a finished utterance is thrown away"


def test_the_window_reopens_on_todays_entries_with_where_each_one_is(tmp_path):
    today = datetime.now().replace(hour=9, minute=0, second=0, microsecond=0)
    lines = [
        {"heard_at": (today - timedelta(days=1)).isoformat(), "kind": "note", "text": "yesterday", "sent": True},
        {"heard_at": today.isoformat(), "kind": "note", "text": "went in", "sent": True, "closed_by": "silence"},
        {"heard_at": today.isoformat(), "kind": "note", "text": "was offline", "sent": False},
        {"heard_at": today.isoformat(), "kind": "note", "text": "refused", "sent": False, "refused": True},
    ]
    log = tmp_path / "heard.jsonl"
    log.write_text("\n".join(json.dumps(line) for line in lines) + "\nnot json\n")
    spool = tmp_path / "spool.jsonl"
    spool.write_text("{}\n")
    assert [(e["text"], e["status"]) for e in ear_tool.earlier_entries(log, spool)] == [
        ("went in", "sent"), ("was offline", "waiting"), ("refused", "refused")]
    spool.unlink()          # the spool drained since: the offline one is in the journal now
    assert [e["status"] for e in ear_tool.earlier_entries(log, spool)] == ["sent", "sent", "refused"]


def test_the_window_reopens_on_the_keepers_answers_and_leaves_deleted_entries_out(tmp_path):
    """What a restart has to bring back. The log is append-only, and an entry
    is written down the moment it is sent — before the Keeper has answered it
    — so the answer arrives as a later line naming the same card, and whether
    she deleted it is another. Without folding those back in, the page came
    back showing every entry of the day with nothing underneath it."""
    today = datetime.now().replace(hour=9, minute=0, second=0, microsecond=0)
    lines = [
        {"heard_at": today.isoformat(), "kind": "note", "text": "answered at once", "sent": True,
         "closed_by": "command", "card": "c1", "reply": "said back straight away"},
        {"heard_at": today.isoformat(), "kind": "note", "text": "answered later", "sent": True,
         "closed_by": "command", "card": "c2"},
        {"heard_at": today.isoformat(), "card": "c2", "reply": "the Keeper took a minute"},
        {"heard_at": today.isoformat(), "kind": "note", "text": "she deleted this", "sent": True,
         "closed_by": "silence", "card": "c3"},
        {"heard_at": today.isoformat(), "card": "c3", "deleted": True},
        # a change naming a card from before today, or one never written down:
        # nothing to fold it onto, and it must not become an entry of its own
        {"heard_at": today.isoformat(), "card": "gone", "reply": "answering nothing"},
    ]
    log = tmp_path / "heard.jsonl"
    log.write_text("\n".join(json.dumps(line) for line in lines) + "\n")
    spool = tmp_path / "spool.jsonl"

    back = ear_tool.earlier_entries(log, spool)
    assert [(e["text"], e["reply"]) for e in back] == [
        ("answered at once", "said back straight away"),
        ("answered later", "the Keeper took a minute")], "deleted gone, answers kept"
    assert [e["card"] for e in back] == ["c1", "c2"], "the card is carried back, so it can be deleted"
    assert all("deleted" not in entry for entry in back), "the fold leaves no bookkeeping behind"


def test_deleting_an_entry_from_the_page_takes_the_right_card_and_only_then_lets_it_go(ear):
    """Deleting from the listening page. What matters is that the page and the
    journal never disagree: the row leaves only once the server says the card
    is really gone, a refusal leaves it where it is and says why, and the
    deletion is written down so the next restart doesn't bring it back."""
    import window as windows
    asked, answer = [], {"ok": True}

    def delete_card(card):
        asked.append(card)
        return answer
    ear.sender.delete_card = delete_card
    ear.window = windows.Window(ear.actions.put, port=0, device="kitchen-mac", key="k")
    try:
        number = ear.window.add_entry(kind="note", text="a thought", status="sent", card="card-7")
        ear.window.update_entry(number, reply="the Keeper said something")

        # the server refuses it: the card is older than a day and locked
        answer = {"ok": False, "refused": 409, "message": "card card-7 is locked — it was saved more than 24 hours ago"}
        ear.delete_entry(number)
        assert asked == ["card-7"], "the card the entry became, not its number on the page"
        still = ear.window.entry(number)
        assert still is not None and still["status"] == "sent", "refused: it stays where it was"
        assert "locked" in still["trouble"], "and says why, in the server's own words"

        # she tries again and it works
        answer = {"ok": True, "deleted": ["card-7"]}
        ear.delete_entry(number)
        assert ear.window.entry(number) is None, "gone from the page once the journal let it go"
        assert ear.delete_entry(number) is None, "and asking again is harmless"

        deleted = [json.loads(line) for line in ear.heard_log.read_text().splitlines()]
        assert {"card": "card-7", "deleted": True}.items() <= deleted[-1].items(), \
            "written down, so a restart doesn't bring it back"
    finally:
        ear.window.close()


def test_an_entry_the_ear_cannot_place_in_the_journal_is_never_said_to_be_deleted(ear):
    """The honest half of deleting. An entry that never reached the journal
    can simply leave the page. One that did reach it but whose card the ear
    never wrote down cannot be deleted at all — and must not be taken off the
    page, because the card would still be in the journal with nothing here
    left to say so."""
    import window as windows
    ear.sender.delete_card = lambda card: pytest.fail(f"should not have asked to delete {card}")
    ear.window = windows.Window(ear.actions.put, port=0, device="kitchen-mac", key="k")
    try:
        never_sent = ear.window.add_entry(kind="note", text="the server was away", status="waiting")
        ear.delete_entry(never_sent)
        assert ear.window.entry(never_sent) is None, "it was never in the journal: it can just go"

        no_card = ear.window.add_entry(kind="note", text="saved before cards were kept", status="sent")
        ear.delete_entry(no_card)
        left = ear.window.entry(no_card)
        assert left is not None, "still in the journal, so still on the page"
        assert "still in the journal" in left["trouble"]
    finally:
        ear.window.close()


# ---- the pop-up: when it comes up and when it puts itself away ---------------

def test_the_popup_comes_up_for_an_entry_and_goes_away_after_it_is_settled():
    popper = ear_popup.Popper(linger_seconds=20)
    quiet = {"draft": {"text": ""}, "entries": [{"n": 3, "status": "sent", "awaiting": False}]}
    assert popper.feed(quiet, 0.0) is None, "entries from before it started don't pop it"
    talking = {"draft": {"text": "Hello"}, "entries": quiet["entries"]}
    assert popper.feed(talking, 1.0) == "show"
    assert popper.feed(talking, 50.0) is None, "it stays for as long as the entry is open"
    thinking = {"draft": {"text": ""}, "entries": quiet["entries"] + [{"n": 4, "status": "sent", "awaiting": True}]}
    assert popper.feed(thinking, 51.0) is None
    assert popper.feed(thinking, 79.0) is None, "and while the Keeper thinks (it is asked every moment, as here)"
    answered = {"draft": {"text": ""}, "entries": quiet["entries"] + [{"n": 4, "status": "sent", "awaiting": False}]}
    assert popper.feed(answered, 80.0) is None, "time to read the reply"
    assert popper.feed(answered, 98.0) is None
    assert popper.feed(answered, 100.0) == "hide"
    # an entry that closes before the pop-up ever saw its draft still pops it
    command = {"draft": {"text": ""}, "entries": answered["entries"] + [{"n": 5, "status": "sent", "awaiting": False}]}
    assert popper.feed(command, 200.0) == "show"


def test_the_popup_stays_up_while_the_reply_plays_and_goes_after_the_linger():
    popper = ear_popup.Popper(linger_seconds=20)
    quiet = {"draft": {"text": ""}, "entries": []}
    popper.feed(quiet, 0.0, wall=1000.0)
    # 30 words at 180 a minute: ten seconds of words, starting at wall 1000
    reply = {"draft": {"text": ""}, "entries": [],
             "speaking": {"text": " ".join(["word"] * 30), "started_at": 1000.0, "words_per_minute": 180}}
    assert popper.feed(reply, 1.0, wall=1001.0) == "show"
    assert popper.feed(reply, 9.9, wall=1009.9) is None, "the last words are still playing"
    assert popper.feed(reply, 10.2, wall=1010.2) is None
    assert popper.feed(reply, 29.5, wall=1029.5) is None, "twenty seconds to finish reading after the last word"
    assert popper.feed(reply, 30.0, wall=1030.0) == "hide"


def test_the_popup_opens_little_at_the_keyboard_and_big_when_she_is_away():
    """The two sizes, and the whole point of them: a panel beside her work
    while she is working, the across-the-room view when she is not at the
    machine. Speech is not an input event, so narrating from bed keeps the
    idle clock climbing, which is what makes the rule readable at all.

    The rest of this is the two rules that keep it from being twitchy. The
    size is settled once per show and never judged again while the window is
    up — one that resized itself mid-reply would be horrible. The single
    exception runs in one direction only: big drops to little when she comes
    back to the keyboard, and little never grows on its own, so the two sizes
    cannot flap between each other."""
    since = {"touch": 0.0}
    popper = ear_popup.Popper(linger_seconds=20, big_after=180,
                              idle=lambda: since["touch"])
    talking = {"draft": {"text": "Hello"}, "entries": []}
    quiet = {"draft": {"text": ""}, "entries": []}
    popper.feed(quiet, 0.0)

    # at the keyboard: the little panel, beside what she is working in
    since["touch"] = 4.0
    assert popper.feed(talking, 1.0) == "show"
    assert popper.size == "little"
    since["touch"] = 600.0        # she stops typing mid-entry and only talks
    assert popper.feed(talking, 2.0) is None, "settled once; not re-judged under her eyes"
    assert popper.size == "little"
    assert popper.feed(quiet, 40.0) == "hide"

    # away from the machine: the whole screen, which is what big is for
    since["touch"] = 600.0
    assert popper.feed(talking, 50.0) == "show"
    assert popper.size == "big"

    # she comes back and touches the keyboard: full screen is in her way now
    since["touch"] = 0.1
    assert popper.feed(talking, 51.0) == "shrink"
    assert popper.size == "little"
    for moment in (52.0, 70.0, 300.0):
        assert popper.feed(talking, moment) is None, "little never grows back on its own"
    assert popper.size == "little"

    # a size she picked herself is not taken back off her while it is up
    assert popper.feed(quiet, 400.0) == "hide"
    since["touch"] = 600.0
    assert popper.feed(talking, 420.0) == "show"
    assert popper.size == "big"
    popper.resize_by_hand("big")
    since["touch"] = 0.1
    assert popper.feed(talking, 421.0) is None, "hers to keep: no shrink out from under her"
    assert popper.size == "big"
    # and once it has gone away, the next show settles the size afresh
    assert popper.feed(quiet, 460.0) == "hide"
    since["touch"] = 2.0
    assert popper.feed(talking, 480.0) == "show"
    assert popper.size == "little" and not popper.size_by_hand


def test_a_mac_that_wont_say_how_long_she_has_been_away_opens_little():
    """Where the Mac won't answer (no Quartz, as on the machine these tests
    run on), the window must still appear, and it opens little: the safer of
    the two to be wrong about, since a surprise big one takes the display."""
    popper = ear_popup.Popper(linger_seconds=20, idle=lambda: None)
    popper.feed({"draft": {"text": ""}, "entries": []}, 0.0)
    assert popper.feed({"draft": {"text": "Hello"}, "entries": []}, 1.0) == "show"
    assert popper.size == "little"


def test_a_popup_she_opened_herself_stays_until_she_puts_it_away():
    """One rule decides it: what the ear opened it closes again once things go
    quiet, and what she opened stays until she puts it away. So an opened
    window is not taken off her however long the ear has nothing to say."""
    popper = ear_popup.Popper(linger_seconds=20, idle=lambda: 4.0)
    quiet = {"draft": {"text": ""}, "entries": []}
    talking = {"draft": {"text": "Hello"}, "entries": []}
    popper.feed(quiet, 0.0)
    popper.open_by_hand()
    assert popper.showing and popper.size == "little", "asking for it means she is right there"
    for moment in (1.0, 30.0, 600.0, 90000.0):
        assert popper.feed(quiet, moment) is None, "hers to put away, not the ear's to take"
    assert popper.feed(talking, 90001.0) is None, "and talking doesn't change a window she opened"


def test_a_paused_ear_pops_the_window_up_once_so_resume_can_be_reached():
    """The trap this closes: while paused nothing is ever in flight, so nothing
    else in Popper would pop the window up — and Resume is a button on that
    page. A pause also outlives a restart, so a paused ear comes back at login
    recording nothing. It must show itself, once, and then leave."""
    popper = ear_popup.Popper(linger_seconds=20)
    paused = {"state": "paused", "draft": {"text": ""}, "entries": [{"n": 3, "status": "sent", "awaiting": False}]}
    # it was already paused when the pop-up started: that still counts
    assert popper.feed(paused, 0.0) == "show"
    assert popper.feed(paused, 19.0) is None, "long enough to read it and press Resume"
    assert popper.feed(paused, 21.0) == "hide"
    for moment in (22.0, 300.0, 9000.0):
        assert popper.feed(paused, moment) is None, "a pause left on doesn't sit on the screen"
    # resumed and talking again: the ordinary pop-up still works
    talking = {"state": "hearing", "draft": {"text": "Hello"}, "entries": paused["entries"]}
    assert popper.feed(talking, 9001.0) == "show"
    # and pausing from the window shows it again, confirming the pause
    assert popper.feed({"state": "paused", "draft": {"text": ""}, "entries": paused["entries"]}, 9002.0) is None
    assert popper.feed(talking, 9400.0) is None, "still up: the new pause renewed the linger"


def test_closing_the_popup_puts_it_away_until_the_next_entry_and_opening_holds_it():
    """Closing and opening by hand. One rule decides all of it: what the ear
    opened it closes again once things go quiet, and what she opened stays
    until she puts it away. Closing is the exception on purpose — it yields to
    the next entry, which is how talking brings the window back."""
    popper = ear_popup.Popper(linger_seconds=20)
    talking = {"draft": {"text": "Hello"}, "entries": []}
    quiet = {"draft": {"text": ""}, "entries": []}
    popper.feed(quiet, 0.0)
    assert popper.feed(talking, 1.0) == "show"

    # closed mid-entry: it must not bounce straight back while she is still talking
    popper.close()
    assert popper.feed(talking, 2.0) is None
    assert popper.feed(talking, 30.0) is None, "still the entry she closed it on"
    assert popper.feed(quiet, 31.0) is None, "and it doesn't reappear just because she stopped"
    assert popper.feed(talking, 60.0) == "show", "the next entry brings it back: talking opens it"

    # opened from the menu bar with nothing happening at all: it stays
    popper.close()
    assert popper.feed(quiet, 61.0) is None
    popper.open_by_hand()
    assert popper.feed(quiet, 62.0) is None
    assert popper.feed(quiet, 600.0) is None, "opened by hand, so it waits for her"
    # and putting it away from there hands it back to the ear again
    popper.close()
    assert popper.closed and not popper.held_open
    assert popper.feed(quiet, 700.0) is None


def test_the_opener_app_opens_the_window_from_wherever_it_was():
    """The little app in the Dock or the Finder sidebar. It can't talk to the
    pop-up — that's another process — so it presses the ear's open-window door
    and the ear counts the asks up; the pop-up sees the count change in the
    picture it already reads. A count rather than a flag, so asking twice is
    two asks, and the count it starts on is never acted on: a pop-up that
    restarts must not fly open because of an ask from before it existed."""
    popper = ear_popup.Popper(linger_seconds=20)

    def picture(opens, talking=False):
        return {"draft": {"text": "Hello" if talking else ""}, "entries": [], "open_window": opens}

    # a count already standing when the pop-up starts is history, not an ask
    assert popper.feed(picture(7), 0.0) is None
    assert popper.feed(picture(7), 1.0) is None

    # pressed: open, and held open afterwards because she asked for it
    assert popper.feed(picture(8), 2.0) == "open"
    assert popper.held_open and popper.showing
    assert popper.feed(picture(8), 600.0) is None, "stays until she puts it away"

    # pressed again while it is up in the big view: it has to come back to the
    # little panel, so it is still an "open" even though it was already on screen
    popper.resize_by_hand("big")
    assert popper.feed(picture(8), 601.0) is None
    assert popper.feed(picture(9), 602.0) == "open"
    assert popper.held_open and popper.size == "little"

    # and pressed after she closed it
    popper.close()
    assert popper.feed(picture(9), 603.0) is None
    assert popper.feed(picture(10), 604.0) == "open"
    assert popper.showing


# ---- always running: the launch agent ---------------------------------------

def test_the_installed_ear_is_an_app_that_asks_for_the_microphone_and_hides_the_secret():
    typed = ["--url", "https://exo", "--secret", "s3cret", "--voice", "Ava Premium", "--install", "--device", "2"]
    arguments = ear_tool.carried_arguments(typed)
    assert arguments == ["--voice", "Ava Premium", "--device", "2"]
    launcher = ear_tool.launcher_script("/venv/python3", "/ear folder/ear.py", arguments,
                                        {"EXO_EAR_URL": "https://exo", "EXO_EAR_SECRET": "s3cret"}, "/logs/ear.log")
    # the launcher is real shell: run it with `exec` swapped for `echo` and read what it would start
    import subprocess
    shown = subprocess.run(["sh", "-c", launcher.replace("exec ", "echo \"$EXO_EAR_SECRET\" ").replace(">> /logs/ear.log 2>&1", "")],
                           capture_output=True, text=True).stdout.split()
    assert shown == ["s3cret", "/venv/python3", "/ear", "folder/ear.py", "--voice", "Ava", "Premium", "--device", "2"]
    assert "'/ear folder/ear.py'" in launcher and "'Ava Premium'" in launcher, "spaces survive as one argument"
    assert "s3cret" not in launcher.splitlines()[-1], "the secret is a setting, never on the command line"
    assert ear_tool.app_info("ear")["NSMicrophoneUsageDescription"], "without this macOS hands over silence and never asks"
    plist = ear_tool.agent_plist("/Users/x/Applications/The Ear.app", "/logs/ear.log")
    assert plist["ProgramArguments"][0] == "/usr/bin/open" and plist["ProgramArguments"][-1].endswith("The Ear.app")
    assert plist["RunAtLoad"] and plist["KeepAlive"], "starts at login and comes back if it stops"
    assert "s3cret" not in str(plist)


def test_a_bare_reinstall_keeps_the_url_secret_and_options_the_installed_ear_has(tmp_path):
    installed = tmp_path / "launch.sh"
    installed.write_text(ear_tool.launcher_script(
        "/venv/python3", "/ear folder/ear.py", ["--voice", "Ava Premium", "--light", "lifx {state}", "--no-sounds", "--keeper-voice", "Daniel", "--voice-port", "9000"],
        {"EXO_EAR_URL": "https://exo", "EXO_EAR_SECRET": "s3 cret'x"}, "/logs/ear.log"))
    args = __import__("argparse").Namespace(url="", secret="")
    previous = ear_tool.reuse_installed(args, installed)
    assert (args.url, args.secret) == ("https://exo", "s3 cret'x")
    assert previous == ["--voice", "Ava Premium", "--light", "lifx {state}", "--no-sounds", "--keeper-voice", "Daniel", "--voice-port", "9000"]
    given = __import__("argparse").Namespace(url="https://new", secret="")
    ear_tool.reuse_installed(given, installed)
    assert (given.url, given.secret) == ("https://new", "s3 cret'x"), "what she types wins"
    nothing = __import__("argparse").Namespace(url="", secret="")
    assert ear_tool.reuse_installed(nothing, tmp_path / "not-installed.sh") == [] and nothing.url == ""


def test_the_apps_program_is_a_compiled_stand_in_that_becomes_the_launcher(tmp_path):
    """Built and run for real: the compiled program hands over to the script at a path with a space in it."""
    import shutil
    import subprocess
    if not shutil.which("cc"):
        pytest.skip("no C compiler on this machine")
    launcher = tmp_path / "The Ear.app" / "launch.sh"
    launcher.parent.mkdir()
    launcher.write_text("#!/bin/sh\necho launched by the stand-in\n")
    source = tmp_path / "stub.c"
    source.write_text(ear_tool.stub_source(str(launcher)))
    program = tmp_path / "ear"
    assert subprocess.run(["cc", "-o", str(program), str(source)], capture_output=True).returncode == 0
    assert subprocess.run([str(program)], capture_output=True, text=True).stdout == "launched by the stand-in\n"


# ---- the Keeper's voice: designing it once -----------------------------------

from tools.ear import sounds as ear_sounds  # noqa: E402
from tools.ear.voice import design as voice_design  # noqa: E402


def test_designing_the_voice_keeps_what_the_clone_needs_and_warns_when_memory_is_tight():
    # what she types at "1-4, p, r or q": a number keeps one, anything odd asks again
    assert [voice_design.parse_choice(a) for a in ("2", " 4 ", "r", "P", "q", "5", "0", "", "yes")] == \
        [2, 4, "again", "replay", "quit", None, None, None, None]
    # an 8 GB Mac with the ear running is warned, with the way to stop the ear; more memory or no ear isn't
    assert "--uninstall" in voice_design.memory_advice(8 * 2**30, ear_running=True)
    assert voice_design.memory_advice(16 * 2**30, ear_running=True) is None
    assert voice_design.memory_advice(8 * 2**30, ear_running=False) is None
    # keeper.json carries the exact words of keeper.wav: cloning needs them
    keeper = json.loads((ear_tool.pathlib.Path(voice_design.__file__).parent / "voices.json").read_text())["keeper"]
    record = voice_design.keeper_record(keeper["sample"], keeper["description"], keeper["design_model"],
                                        "English", datetime(2026, 12, 29, 21, 0))
    assert record["sample"] == keeper["sample"] and record["made_at"] == "2026-12-29T21:00:00"


# ---- the Keeper's voice: every reply in it, and the fallbacks ----------------

from tools.ear.voice import serve as voice_serve  # noqa: E402


def tone(seconds, rate=16000, level=0.3):
    return [level * math.sin(2 * math.pi * 220 * i / rate) for i in range(int(seconds * rate))]


@pytest.fixture
def voice_server():
    """The real voice server (voice/serve.py) on a free port, with a fake
    model: every reply is two seconds of tone, unless `.slow` is set."""
    made = []

    def synthesize(text):
        made.append(text)
        if server.slow:
            time.sleep(server.slow)
        return tone(2.0), 16000
    speaker = voice_serve.Speaker(synthesize)
    server = voice_serve.make_server(speaker, port=0)
    server.speaker = speaker
    server.slow = 0
    server.made = made
    server.url = f"http://127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def keeper_answers(ear, reply, shown=None):
    """The Keeper answers on the first poll; await_reply speaks it."""
    ear.sender.poll_reply = lambda pending, device: {"done": True, "reply": reply}
    ear.await_reply({"conv": "c", "offset": 0, "card": "k"}, sleep=lambda s: None,
                    clock=iter(range(0, 1000)).__next__, shown=shown)


def test_a_keeper_reply_plays_in_its_own_voice_in_step_with_the_page(windowed, voice_server):
    ear = windowed
    ear.voice.server_url = voice_server.url
    shown = ear.window.add_entry(kind="note", text="A long day.", closed_by="command")
    keeper_answers(ear, "Rest now, the day is done.", shown)
    assert voice_server.made == ["Rest now, the day is done."]
    (played,) = ear.player.voices
    assert ear_sounds.duration(played) == pytest.approx(2.0)
    assert ear.say.said == [], "the Mac voice isn't used when the Keeper's own answers"
    assert ear.is_speaking(), "deaf while its own voice plays"
    speaking = ear.look()["speaking"]
    assert speaking["speaker"] == "keeper" and speaking["voice"] == "keeper" and speaking["n"] == shown
    assert speaking["words_per_minute"] == pytest.approx(6 / 2.0 * 60), "the words keep the sound's pace"
    assert len(speaking["levels"]) == 2.0 * speaking["levels_per_second"], "the wave covers the whole sound"
    ear.player.alive = False
    assert not ear.is_speaking()


def test_a_reply_starts_playing_while_the_rest_of_it_is_still_being_made(windowed, monkeypatch):
    """The point of streaming, end to end through the real voice server: the
    player has sound, the ear is deaf and the page is told, all before the
    model has finished — and every sample still arrives, in order."""
    ear = windowed
    received, may_finish, seen_early = bytearray(), threading.Event(), []

    class Pipe:
        def write(self, sound):
            received.extend(sound)
            seen_early.append((may_finish.is_set(), len(received)))
            may_finish.set()          # only now is the model allowed to make the last piece

        def flush(self): pass
        def close(self): pass

    class Player:
        stdin = Pipe()
        def poll(self): return None

    def pieces(text):
        if text == "Hello there.":
            return                    # the warm-up, said to nobody
        for _ in range(3):
            yield tone(0.8)
            time.sleep(0.2)           # made at four times the speed it plays
        assert may_finish.wait(5), "nothing was played before the last piece"
        yield tone(0.8)
    speaker = voice_serve.Speaker(lambda text: (tone(1.0), 16000), pieces, 16000)
    streaming = voice_serve.make_server(speaker, port=0)
    threading.Thread(target=streaming.serve_forever, daemon=True).start()
    ear.voice.server_url = f"http://127.0.0.1:{streaming.server_address[1]}"
    monkeypatch.setattr(ear_tool, "_play_stream", lambda rate: Player())
    try:
        keeper_answers(ear, "Rest now, the day is done.")
    finally:
        streaming.shutdown()
        streaming.server_close()
    assert seen_early[0][0] is False
    assert bytes(received) == ear_sounds.pcm16(tone(0.8)) * 4
    assert ear.is_speaking() and ear.player.voices == []
    speaking = ear.look()["speaking"]
    assert speaking["voice"] == "keeper" and "preparing" not in speaking
    assert speaking["words_per_minute"] == pytest.approx(6 / 3.2 * 60, abs=0.1), "put right once the length is known"


@pytest.mark.parametrize("speed", [0.6, 0.9, 1.4, 5.0])
def test_a_streamed_reply_never_runs_dry_however_fast_the_voice_is_made(speed):
    """Play a 16 second reply made at each speed: from the moment HoldBack says
    go, there must always be sound left, and a fast voice must not be kept waiting."""
    from tools.ear.reply_stream import HoldBack
    hold_back = HoldBack(" ".join(["word"] * 45))         # guessed a little longer than it is
    began, made = None, 0.0
    while made < 16.0:
        made = min(16.0, made + 0.8)
        now = 1.0 + made / speed
        # each piece comes off the network in two halves, a moment apart
        if began is None and (hold_back.ready(made - 0.4, now) or hold_back.ready(made, now + 0.001)):
            began = now
        if began is not None and made < 16.0:
            next_piece = 1.0 + min(16.0, made + 0.8) / speed
            assert next_piece - began <= made, "the voice would stop mid-sentence"
    if speed > 1:
        assert began is not None and began <= 1.0 + 1.6 / speed + 0.5, "two pieces are enough"


def fake_mac_render(monkeypatch):
    """`say -o file` on a machine without say: write two seconds of tone where it was asked."""
    rendered = []

    def run(command, **kwargs):
        rendered.append(command)
        ear_sounds.write_wav(command[command.index("-o") + 1], tone(1.5, 22050), 22050)
        return __import__("subprocess").CompletedProcess(command, 0, "", "")
    real_which = ear_tool.shutil.which
    monkeypatch.setattr(ear_tool.shutil, "which", lambda name: "/usr/bin/say" if name == "say" else real_which(name))
    monkeypatch.setattr(ear_tool.subprocess, "run", run)
    return rendered


@pytest.mark.parametrize("trouble, logged", [
    ("down", "isn't answering"),
    ("slow", "took too long"),
    ("broken", "answered 500"),
])
def test_when_the_keepers_voice_cannot_answer_the_mac_voice_reads_the_reply(
        windowed, voice_server, monkeypatch, capsys, trouble, logged):
    ear = windowed
    rendered = fake_mac_render(monkeypatch)
    ear.voice.server_url = voice_server.url
    ear.voice.timeout = 0.3
    if trouble == "down":
        ear.voice.server_url = "http://127.0.0.1:9"          # nothing listens there
    elif trouble == "slow":
        voice_server.slow = 1.0
    else:
        voice_server.RequestHandlerClass.do_POST = lambda handler: handler._send(500, b"{}")
    keeper_answers(ear, "Still here.")
    out = capsys.readouterr().out
    assert logged in out and "using the Mac voice instead" in out, "the log says why"
    (command,) = rendered
    assert command[:3] == ["say", "-r", "185"] and command[-1] == "Still here."
    speaking = ear.look()["speaking"]
    assert speaking["voice"] == "mac" and speaking["words_per_minute"] == pytest.approx(2 / 1.5 * 60)
    assert ear.is_speaking() and ear.say.said == []


def test_with_no_designed_voice_the_ear_says_which_step_is_missing_and_uses_the_mac_voice(ear, tmp_path, monkeypatch, capsys):
    voice_dir = tmp_path / "voice-code"
    (voice_dir / "venv" / "bin").mkdir(parents=True)
    monkeypatch.setattr(ear_tool, "VOICE_DIR", voice_dir)
    started = []
    monkeypatch.setattr(ear_tool.subprocess, "Popen", lambda command, **kw: started.append(command))
    args = __import__("argparse").Namespace(neural_voice=True, voice_port=8766)
    assert ear_tool.start_voice(ear, args, tmp_path) is None
    assert "not set up" in capsys.readouterr().out
    (voice_dir / "venv" / "bin" / "python3").write_text("")
    assert ear_tool.start_voice(ear, args, tmp_path) is None
    assert "voice/design.py" in capsys.readouterr().out
    assert started == [] and ear.voice.server_url is None
    keeper_answers(ear, "Hello.")
    assert ear.say.said == ["Hello."], "no file could be made here, so the Mac voice speaks it straight out"


# ---- the ear's own sounds ----------------------------------------------------

def test_the_ears_own_lines_are_sounds_and_words_on_the_page_and_an_error_says_so_without_a_voice(windowed):
    ear = windowed
    ear.handle_utterance("send it", now=1.0)                       # nothing drafted
    speaking = ear.look()["speaking"]
    assert (speaking["text"], speaking["speaker"], speaking["aloud"]) == ("Nothing to send.", "ear", False)
    assert ear.say.said == [] and ear.player.cues == ["notice"] and not ear.is_speaking()
    # an error she must fix: the error sound even with the switch off, words kept on the page, no voice
    ear.look("/do/aloud-off", method="POST")
    ear.do_actions(2.0, ear.heard_log.parent / "paused")
    ear.speak("The ear can't hear. The microphone isn't allowed yet.", warning=True)
    speaking = ear.look()["speaking"]
    assert ear.say.said == [] and ear.player.cues[-1] == "error" and not ear.is_speaking()
    assert (speaking["text"], speaking["warning"]) == ("The ear can't hear. The microphone isn't allowed yet.", True)


def test_sounds_never_make_the_ear_deaf_and_the_blip_comes_once_an_utterance(ear):
    ear.light.set("listening")
    for state in ("hearing", "heard", "drafting", "hearing", "heard", "drafting"):
        ear.light.set(state)
        assert not ear.is_speaking(), "a blip while she talks must not drop her words"
    assert ear.player.cues == ["blip", "blip"]
    ear.light.set("thinking")
    ear.light.set("hearing")                     # she keeps talking while the Keeper thinks
    ear.light.set("thinking")
    assert ear.player.cues == ["blip", "blip", "thinking"], "the thinking chime is once a wait, never a loop"


def test_the_listening_chime_says_ready_at_start_after_a_pause_and_after_a_reply_but_not_otherwise(ear):
    def chimes():
        return ear.player.cues.count("listening")
    ear.light.set("listening")
    ear.maybe_chime(0.0)
    assert chimes() == 1, "at startup"
    ear.maybe_chime(1.0)
    assert chimes() == 1
    # a silent save and the pauses between utterances owe nothing
    ear.handle_utterance("A thought.", now=30.0)
    ear.light.set("hearing"); ear.light.set("drafting")
    ear.tick(100.0)
    ear.light._held_until = 0; ear.light.set("listening")
    ear.maybe_chime(100.0)
    assert chimes() == 1
    # after a pause is lifted
    ear.note_paused(True); ear.light.set("paused")
    ear.note_paused(False); ear.light.set("listening")
    ear.maybe_chime(200.0)
    assert chimes() == 2
    # after a reply finishes playing, and only once it has
    keeper_answers(ear, "Goodnight.")
    ear.light._held_until = 0; ear.light.set("listening")
    ear.maybe_chime(300.0)
    assert chimes() == 2, "never over the Keeper's voice"
    ear.say.alive = False
    ear.maybe_chime(301.0)
    assert chimes() == 3
    # and never twice within ten seconds
    ear.note_paused(True); ear.note_paused(False)
    ear.maybe_chime(305.0)
    assert chimes() == 3
    # --no-sounds: none at all, though the voice still speaks
    ear.args.sounds = False
    ear.note_paused(True); ear.note_paused(False)
    ear.maybe_chime(400.0)
    assert chimes() == 3


def test_the_cues_are_valid_short_and_quiet_and_a_sounds_shape_has_one_value_per_slice(tmp_path):
    import wave
    for name in ear_sounds.CUES:
        path = ear_sounds.make_cue(name, tmp_path)
        with wave.open(str(path)) as sound:
            assert (sound.getnchannels(), sound.getsampwidth()) == (1, 2)
            frames = sound.readframes(sound.getnframes())
        loudest = max(abs(v) for v in __import__("struct").unpack(f"<{len(frames) // 2}h", frames)) / 32767
        assert ear_sounds.duration(path) <= 0.75, f"{name} is a cue, not a tune"
        assert 0.05 < loudest < 0.3, f"{name} should be heard but never startle"
    assert ear_sounds.duration(ear_sounds.make_cue("blip", tmp_path)) < 0.15
    clip = ear_sounds.write_wav(tmp_path / "two.wav", tone(2.0, 22050), 22050)
    shape = ear_sounds.envelope(clip, per_second=20)
    assert len(shape) == 40 and max(shape) == 1.0


def test_the_light_command_still_runs_once_per_state_change(monkeypatch):
    ran = []
    monkeypatch.setattr(ear_tool.subprocess, "Popen", lambda command, **kw: ran.append(command))
    light = ear_tool.Light("bulb {state}", on_change=lambda state: None)
    for state in ("listening", "listening", "hearing", "hearing", "heard", "drafting", "thinking", "sent"):
        light.set(state)
    assert ran == ["bulb listening", "bulb hearing", "bulb heard", "bulb drafting", "bulb thinking", "bulb sent"]


# ---- the living background: her voice's loudness on the page ------------------

def open_stream(ear):
    """An /events request held open, read line by line, the way the page reads it."""
    import http.client
    address = urllib.parse.urlparse(ear.window.url)
    connection = http.client.HTTPConnection(address.hostname, address.port, timeout=5)
    connection.request("GET", f"/events?{address.query}")
    return connection, connection.getresponse()


def next_event(response):
    """One server-sent event: (its name or None, its data)."""
    name, data = None, None
    while True:
        line = response.fp.readline().decode().rstrip("\n")
        if line.startswith("event: "):
            name = line[7:]
        elif line.startswith("data: "):
            data = line[6:]
        elif line == "" and data is not None:
            return name, json.loads(data)


def test_her_voice_reaches_the_page_as_level_events_that_are_never_in_the_picture(windowed):
    ear = windowed
    connection, response = open_stream(ear)
    assert next_event(response)[0] is None, "the whole picture first, unnamed"
    cutter = segmenter.Segmenter(threshold=0.01)
    frames = quiet(5) + voice(20) + quiet(60)
    seen = []
    for index, frame in enumerate(frames):        # read each send as it goes, as a page in real time does
        cutter.feed(frame)
        sent_before = ear._level_sent
        ear.hear_level(frame, cutter, now=0.03 + index * 0.03)
        if ear._level_sent != sent_before:
            name, data = next_event(response)
            assert name == "level", "levels change nothing in the picture, so no picture is sent"
            seen.append(data["levels"])
    assert seen[-1] == [0.0], "when she stops, the wave is told to settle"
    assert max(max(levels) for levels in seen) > 0.5, "speech shows as a shape"
    # open for about 1.8 s (0.6 s of voice, then 1.2 s of quiet closes it): ~18 sends, not ~60 frames
    assert 14 <= len(seen) <= 20, "about ten a second, not one per frame"
    assert "levels" not in json.dumps(ear.look()), "/state is the picture only"
    connection.close()


def test_a_page_that_stops_reading_is_never_dropped_for_levels_and_still_gets_the_next_picture(windowed):
    ear = windowed
    connection, response = open_stream(ear)
    next_event(response)
    for _ in range(5000):                         # the page reads nothing meanwhile
        ear.window.set_level([0.5, 0.6, 0.4])
    ear.window.set_state("hearing")
    assert ear.window.watched(), "levels never fill the queue that drops a page"
    while True:
        name, data = next_event(response)
        if name is None:
            break
    assert data["state"] == "hearing"
    connection.close()


def test_the_ears_own_chimes_cannot_start_an_utterance_but_the_blip_does_not_hold_her_back(ear):
    ear.light.set("listening")
    ear.light.set("sent")                                    # the done sound plays
    assert ear.cue_playing(time.monotonic()), "the microphone hears it: no new utterance may begin on it"
    assert not ear.cue_playing(time.monotonic() + 1.5), "and only while it sounds"
    ear._cue_until = ear.light._held_until = 0
    ear.light.set("listening"); ear.light.set("hearing")     # the blip, while she talks
    assert ear.player.cues[-1] == "blip" and not ear.cue_playing(time.monotonic())


def test_sound_recorded_while_the_keeper_spoke_is_never_taken_for_her_however_late_it_is_read(ear):
    before = time.monotonic()
    keeper_answers(ear, "Rest now.")                  # the voice starts playing
    during = time.monotonic()
    time.sleep(0.01)
    ear.say.alive = False                             # and stops
    assert not ear.is_speaking()
    # the loop was busy: it reads frames recorded during the voice only now
    assert ear.heard_itself(during), "the Keeper's own words, read late, are still its own"
    assert ear.heard_itself(time.monotonic() + 0.3), "and the echo just after"
    assert not ear.heard_itself(before - 1), "what she said before it is hers"
    assert not ear.heard_itself(time.monotonic() + 1.0), "and so is what she says after"


# ---- the window as an ordinary Mac app --------------------------------------

def test_the_opener_app_can_hold_the_window_and_still_opens_when_pressed(tmp_path):
    """Built and run for real: pressed (no arguments) the app runs the opener
    script; handed a script, it runs it in Python inside itself — which is what
    gives the window its own Dock icon — and in the venv it was built from."""
    import shutil
    import subprocess
    from tools.ear import mac_window
    library = mac_window.python_library()
    if sys.platform != "darwin" or not library or not shutil.which("cc"):
        pytest.skip("needs a Mac, a framework Python and a C compiler")
    app = tmp_path / "Open The Ear.app"
    info = {**ear_tool.opener_info("open-the-ear"), mac_window.HOLDS_WINDOW: True}
    assert ear_tool.build_app(app, info, "#!/bin/sh\necho opened\n", "open-the-ear", tmp_path, library) == ""
    program = mac_window.window_program(app)
    assert subprocess.run([program], capture_output=True, text=True).stdout == "opened\n"
    inside = subprocess.run([program, "-c", "import sys; print(sys.prefix, sys.argv[1])", "http://page"],
                            capture_output=True, text=True).stdout.split()
    assert inside == [sys.prefix, "http://page"]


def test_an_opener_that_cannot_hold_the_window_leaves_it_to_plain_python(tmp_path):
    """An app built before this, or the fallback build, must not be handed the
    window: its program would only ask the ear to open one, for ever."""
    from tools.ear import mac_window
    app = tmp_path / "Open The Ear.app"
    assert mac_window.window_program(app) == "", "not installed at all"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    program = app / "Contents" / "MacOS" / "open-the-ear"
    program.touch(mode=0o755)
    import plistlib
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps(ear_tool.opener_info("open-the-ear")))
    assert mac_window.window_program(app) == ""


# ---- hearing: Parakeet, and Whisper behind it --------------------------------

def test_the_ear_hears_with_parakeet_and_falls_back_to_whisper_and_comes_back():
    """Through the real hearing server with a fake model: the sound arrives
    whole, a server that is loading or gone costs no words, and Whisper is
    loaded only when needed and let go afterwards."""
    from tools.ear.voice import hear
    heard, loaded = [], []

    class Whisper:
        def __init__(self): loaded.append(self)
        def transcribe(self, samples): return "from whisper"
    listener = hear.Listener()
    server = hear.make_server(listener, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    fast = ear_tool.FastTranscriber(Whisper, f"http://127.0.0.1:{server.server_address[1]}")
    try:
        assert not fast.ready() and fast.transcribe([0.0, 0.5]) == "from whisper", "still loading"
        listener.transcribe = lambda sound: heard.append(sound) or "from parakeet"
        assert fast.ready() and fast.transcribe([0.0, 0.5, -1.0, 2.0]) == "from parakeet"
        assert heard == [ear_sounds.pcm16([0.0, 0.5, -1.0, 1.0])], "too loud is clipped, not wrapped round"
        assert fast._whisper is None

        def breaks(sound):
            raise RuntimeError("no")
        listener.transcribe = breaks
        assert fast.transcribe([0.1]) == "from whisper" and len(loaded) == 2
    finally:
        server.shutdown()
        server.server_close()


def test_eager_live_words_show_at_once_all_but_the_one_still_being_said():
    shown = []
    fake = FakeLiveTranscriber(["Today the bre", "Today the bread fin", "Today the bread fin"])
    live = ear_tool.LiveWords(fake, shown.append, start=False, every=0.25, eager=True)
    audio = lambda: [0.1] * 100
    assert not live.offer(audio, 10.0) and not live.offer(audio, 10.8), "under a second is only a guess"
    for now in (11.0, 11.3, 11.6):
        assert live.offer(audio, now)
        live.step(block=False)
    assert shown == ["Today the", "Today the bread", "Today the bread fin"], "the last word once two passes agree"

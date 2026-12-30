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
  - a transcript the server couldn't take is spooled and replayed, in order.
No microphone, no Whisper: frames are synthetic, the network is a fake.
"""
import json
import math
import time
import urllib.error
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
    assert body["pending"] == {"conv": conv_id, "offset": 1234, "card": body["id"]}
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
    assert client.post("/api/ear/reply", json=poll).get_json() == {"done": False}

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

    def send(self, payload, timeout=None):
        self.sent.append((payload, timeout))
        return {"ok": True, "id": "x", "reply": "I heard the bread rose." if payload.get("closed_by") == "command"
                or payload["kind"] == "command" else ""}


class FakeSay:
    def __init__(self):
        self.said = []
        self.alive = False

    def __call__(self, text, voice=None, rate=None):
        self.said.append(text)
        self.rate = rate
        self.alive = True
        return self

    def poll(self):
        return None if self.alive else 0


@pytest.fixture
def ear(tmp_path, monkeypatch):
    monkeypatch.setattr(ear_tool, "Transcriber", lambda model, language: None)
    say = FakeSay()
    monkeypatch.setattr(ear_tool, "_say", say)
    args = __import__("argparse").Namespace(
        light=None, model="small", language="en", dry_run=False, url="https://exo", secret="s",
        draft_timeout=60.0, close_phrase=[], device_name="kitchen-mac", speak=True, voice=None,
    )
    ear = ear_tool.Ear(args, tmp_path)
    ear.sender = FakeSender()
    ear.say = say
    return ear


def test_an_entry_sent_on_purpose_is_spoken_back_and_the_ear_goes_deaf_meanwhile(ear):
    ear.handle_utterance("Today the bread finally rose.", now=10.0)
    assert ear.sender.sent == [] and ear.light.state == None and ear.idle_state() == "drafting"
    ear.handle_utterance("send it", now=20.0)
    payload, timeout = ear.sender.sent[0]
    assert payload["closed_by"] == "command" and payload["text"] == "Today the bread finally rose."
    assert timeout == ear.REPLY_TIMEOUT, "a reply means a model call: wait for it"
    assert ear.say.said == ["I heard the bread rose."]
    assert ear.light.state == "sent"
    assert ear.is_speaking(), "frames are dropped while the reply plays"
    ear.say.alive = False
    assert not ear.is_speaking()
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
    assert ear.say.said == ["The Keeper is still thinking. The answer will be in the journal."]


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
    assert ear.say.said == ["I heard the bread rose."]
    assert ear.draft.pending and ear.draft.text == "First thought of the morning."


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
    speaking = ear.look()["speaking"]
    (entry,) = ear.look()["entries"]
    assert (speaking["text"], speaking["n"], speaking["aloud"]) == ("I heard the bread rose.", entry["n"], False)
    assert speaking["words_per_minute"] == ear_tool.DEFAULT_SPEECH_RATE and speaking["started_at"] <= time.time()

    again = ear_tool.Ear(ear.args, tmp_path)          # the ear restarts: the switch is still off
    assert not again.aloud()
    ear.look("/do/aloud-on", method="POST")
    ear.do_actions(4.0, tmp_path / "paused")
    ear.handle_utterance("Hey exo, are you there", now=5.0)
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


def test_a_minimized_popup_stays_the_bar_until_it_is_pulled_back_up():
    """Minimizing is a standing choice, not a pause: the bar at the bottom
    stays whatever the ear is doing, and does not put itself away — otherwise
    there would be nothing left to pull up. Pulled back up it is an ordinary
    pop-up again, gone once things have been quiet for a while."""
    popper = ear_popup.Popper(linger_seconds=20)
    talking = {"draft": {"text": "Hello"}, "entries": []}
    quiet = {"draft": {"text": ""}, "entries": []}
    popper.feed(quiet, 0.0)
    assert popper.feed(talking, 1.0) == "show"
    popper.minimize()
    assert popper.feed(talking, 2.0) is None, "it is the bar now; the window is left alone"
    assert popper.feed(quiet, 30.0) is None, "and the bar does not put itself away"
    for moment in (60.0, 600.0, 90000.0):
        assert popper.feed(quiet, moment) is None, "however long it is quiet"
    assert popper.feed(talking, 90001.0) is None, "and talking again doesn't take the screen back"
    # she opens it herself: it stays open, because she asked for it open
    popper.open_full()
    assert popper.feed(quiet, 90003.0) is None
    for moment in (90030.0, 90600.0, 180000.0):
        assert popper.feed(quiet, moment) is None, "hers to close, not the ear's to take away"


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
    popper.open_full()
    assert popper.feed(quiet, 62.0) is None
    assert popper.feed(quiet, 600.0) is None, "opened by hand, so it waits for her"
    # and minimizing from there hands it back to the bar
    popper.minimize()
    assert popper.minimized and not popper.held_open
    assert popper.feed(quiet, 700.0) is None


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
        "/venv/python3", "/ear folder/ear.py", ["--voice", "Ava Premium", "--light", "lifx {state}"],
        {"EXO_EAR_URL": "https://exo", "EXO_EAR_SECRET": "s3 cret'x"}, "/logs/ear.log"))
    args = __import__("argparse").Namespace(url="", secret="")
    previous = ear_tool.reuse_installed(args, installed)
    assert (args.url, args.secret) == ("https://exo", "s3 cret'x")
    assert previous == ["--voice", "Ava Premium", "--light", "lifx {state}"]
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

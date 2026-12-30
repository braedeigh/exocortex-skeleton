"""The swarm helper (swarm_helper.py), with the model call faked.

What these pin: a helper run is handed the current summaries plus what's new,
its answer REPLACES the summaries, each member's summary comes from a call of
its own (and a member with nothing new gets none), everything it read and
wrote is recorded, its messages go only to members, questions in its mailbox
are answered in the same run, runs are debounced after member turns, never two
at once, and mail or a summary is never lost to a run that fails.
"""
import json

import pytest

import config
import peermail
import sqlstore
import store
import swarm_helper
import swarms
from routes import observatory


# Taken before the `swarm` fixture switches detached runs off.
_REAL_SPAWN = swarm_helper._spawn


def _seed(*conv_ids, **fields):
    (store.DATA_DIR / "bot_chats").mkdir(parents=True, exist_ok=True)
    with store.mutate("bot_chats/index", {}) as index:
        for cid in conv_ids:
            index[cid] = {"title": f"title {cid}", "lane": "coding", **fields}


@pytest.fixture
def swarm(data_dir, monkeypatch):
    """Two sessions that have talked, with the helper's model faked and no
    detached processes."""
    monkeypatch.setattr(swarm_helper, "_spawn", lambda *a, **k: True)
    # Mail to a member would start a real agent; never from here.
    monkeypatch.setattr(observatory, "_spawn_host", lambda *a, **k: True)
    monkeypatch.setattr(observatory, "CLAUDE_BIN", "/nowhere/claude")
    _seed("2026-09-27.100000", "2026-09-27.110000")
    (store.DATA_DIR / "bot_chats" / "2026-09-27.100000.jsonl").write_text(
        json.dumps({"type": "user", "text": "build the pond page", "ts": "2026-09-27T10:00:00"}) + "\n")
    peermail.send("2026-09-27.110000", "I'm editing pond.py too", from_conv="2026-09-27.100000")
    peermail.send("2026-09-27.100000", "ok", from_conv="2026-09-27.110000")
    peermail.send("2026-09-27.110000", "thanks", from_conv="2026-09-27.100000")
    [swarm_id] = swarms.sync()
    return swarm_id


def _fake_model(monkeypatch, answer, seen=None, sessions=None):
    """Fake both kinds of call: the swarm's own, and the one per member.
    `sessions` collects each member call's input."""
    def call(text):
        if seen is not None:
            seen.append(text)
        return answer, 0.01

    def call_session(text):
        if sessions is not None:
            sessions.append(text)
        conv = text.split()[2]
        return {"summary": f"summary of {conv}"}, 0.001
    monkeypatch.setattr(swarm_helper, "_call_model", call)
    monkeypatch.setattr(swarm_helper, "_call_session", call_session)


def test_a_run_reads_whats_new_and_replaces_the_summaries(swarm, monkeypatch):
    seen, sessions = [], []
    _fake_model(monkeypatch, {
        "name": "Pond page", "summary": "Two agents building the pond page.",
        "differences": ["both edit pond.py"], "messages": []}, seen, sessions)
    swarm_helper.run(swarm)
    assert "build the pond page" in seen[0]            # what's new was handed over
    assert "I'm editing pond.py too" in seen[0]        # and the messages between them
    [card] = swarms.overview()
    assert (card["name"], card["summary"]) == ("Pond page", "Two agents building the pond page.")
    member = next(m for m in card["members"] if m["conv"] == "2026-09-27.100000")
    assert member["summary"] == "summary of 2026-09-27.100000"
    # the next run sees only what's new since that summary
    swarm_helper.run(swarm)
    assert "build the pond page" not in seen[1].split("summary of 2026-09-27.100000")[1]


def test_each_member_is_summarised_by_a_call_of_its_own(swarm, monkeypatch):
    """Her ask: "If these aren't written by parallel individual sonnet
    sessions, make these parallel and individual." One call per member that
    did something, holding that member's activity alone; a member with
    nothing new gets no call and keeps its summary; and one member's call
    failing costs nobody else theirs."""
    (store.DATA_DIR / "bot_chats" / "2026-09-27.110000.jsonl").write_text(
        json.dumps({"type": "user", "text": "refactor the pond", "ts": "2026-09-27T10:05:00"}) + "\n")
    sessions = []
    _fake_model(monkeypatch, {"name": "N", "summary": "S", "messages": []}, sessions=sessions)
    swarm_helper.run(swarm)
    assert len(sessions) == 2
    first = next(t for t in sessions if "2026-09-27.100000" in t)
    assert "build the pond page" in first and "refactor the pond" not in first
    # Nothing new for either: the next run makes no member call at all.
    swarm_helper.run(swarm)
    assert len(sessions) == 2
    # One member's call fails: the other's summary is still replaced.
    for conv, ask in (("2026-09-27.100000", "add a heron"), ("2026-09-27.110000", "add a frog")):
        with open(store.DATA_DIR / "bot_chats" / f"{conv}.jsonl", "a") as f:
            f.write(json.dumps({"type": "user", "text": ask, "ts": swarm_helper._now()}) + "\n")

    def flaky(text):
        if "add a frog" in text:
            raise RuntimeError("model down")
        return {"summary": "now adding a heron"}, 0.001
    monkeypatch.setattr(swarm_helper, "_call_session", flaky)
    swarm_helper.run(swarm)
    by_conv = {m["conv"]: m["summary"] for m in swarms.overview()[0]["members"]}
    assert by_conv == {"2026-09-27.100000": "now adding a heron",
                       "2026-09-27.110000": "summary of 2026-09-27.110000"}


def test_every_run_is_recorded_in_full(swarm, monkeypatch):
    _fake_model(monkeypatch, {"name": "N", "summary": "S", "messages": []})
    swarm_helper.run(swarm, trigger="formed")
    conn = sqlstore.open_db()
    [(trigger, text, output, cost)] = conn.execute(
        "SELECT trigger, input, output, cost_usd FROM swarm_helper_runs").fetchall()
    conn.close()
    assert trigger == "formed" and "# Swarm" in text and json.loads(output)["name"] == "N"
    assert cost == pytest.approx(0.011)                # the swarm's call and one member's
    helper = swarm_helper.ensure_helper(swarm)
    log = [json.loads(l) for l in (store.DATA_DIR / "bot_chats" / f"{helper}.jsonl").read_text().splitlines()]
    assert [e["type"] for e in log] == ["assistant", "result"]


def test_its_messages_go_only_to_members(swarm, monkeypatch):
    sent = []
    monkeypatch.setattr(observatory, "peer_send",
                        lambda frm, to, text, mode="inject": sent.append((to, text)))
    _fake_model(monkeypatch, {"name": "N", "summary": "S", "messages": [
        {"to": "2026-09-27.110000", "text": "pull before you edit pond.py"},
        {"to": "stranger", "text": "hello"}]})
    swarm_helper.run(swarm)
    assert sent == [("2026-09-27.110000", "pull before you edit pond.py")]


def test_a_question_to_the_helper_is_answered_in_its_run(swarm, monkeypatch):
    helper = swarm_helper.ensure_helper(swarm)
    question = peermail.send(helper, "what is everyone doing?", kind="B")
    seen = []
    _fake_model(monkeypatch, {"name": "N", "summary": "S", "messages": [
        {"to": "owner", "text": "two agents on the pond page"}]}, seen)
    swarm_helper.run(swarm, "message", [question["id"]])
    assert "from owner: what is everyone doing?" in seen[0]
    log = (store.DATA_DIR / "bot_chats" / f"{helper}.jsonl").read_text()
    assert "what is everyone doing?" in log and "two agents on the pond page" in log


def test_the_helper_is_not_a_member_of_its_own_swarm(swarm, monkeypatch):
    helper = swarm_helper.ensure_helper(swarm)
    peermail.send("2026-09-27.100000", "note", from_conv=helper)
    assert swarms.sync() == {swarm: {"2026-09-27.100000", "2026-09-27.110000"}}


def test_runs_after_member_turns_are_debounced(swarm, monkeypatch):
    spawned = []
    monkeypatch.setattr(swarm_helper, "_spawn", lambda sid, trig, q=(): spawned.append(trig) or True)
    monkeypatch.setattr(config, "SWARM_HELPER_MIN_SEC", 300)
    assert swarm_helper.poke(swarm, "turn") is True
    helper = swarm_helper.ensure_helper(swarm)
    with store.mutate("bot_chats/index", {}) as index:
        index[helper]["helper_last_run"] = swarm_helper._now()
    assert swarm_helper.poke(swarm, "turn") is False       # too soon: noted, not run
    assert store.read("bot_chats/index", {})[helper]["helper_pending"] == "turn"
    assert spawned == ["turn"]


def test_summaries_are_held_to_a_few_labelled_lines(swarm, monkeypatch):
    """Her ask: "Make the helper summaries more separated and succinct ...
    They're too long. Labeled lines." Whatever the model hands back, what is
    stored is short labelled lines — extra lines dropped, long ones cut, list
    and bold marks gone — and the chat post shows each label apart."""
    wall = "\n".join(["- **Goal:** build the pond page.", "", "Where it stands: " + "frogs " * 200,
                      "Next: herons.", "Waiting on: her answer.", "Also: a fifth line.",
                      "And a sixth."])
    monkeypatch.setattr(swarm_helper, "_call_model",
                        lambda text: ({"name": "Pond", "summary": wall, "messages": []}, 0.01))
    monkeypatch.setattr(swarm_helper, "_call_session", lambda text: (
        {"summary": "Now: editing pond.py.\nDone: the heron.\nWaiting on: nothing.\nExtra: no."},
        0.001))
    swarm_helper.run(swarm)
    [card] = swarms.overview()
    lines = card["summary"].splitlines()
    assert [line.split(":")[0] for line in lines] == ["Goal", "Where it stands", "Next", "Waiting on"]
    assert all(len(line) <= swarm_helper.SWARM_SHAPE[1] for line in lines) and "*" not in lines[0]
    member = next(m for m in card["members"] if m["conv"] == "2026-09-27.100000")
    assert member["summary"] == "Now: editing pond.py.\nDone: the heron.\nWaiting on: nothing."
    helper = swarm_helper.ensure_helper(swarm)
    post = json.loads((store.DATA_DIR / "bot_chats" / f"{helper}.jsonl").read_text().splitlines()[0])
    text = post["message"]["content"][0]["text"]
    assert "- **Goal:** build the pond page." in text and "- **Now:** editing pond.py." in text


def test_reshape_rewrites_idle_summaries_without_calling_them_new(swarm, monkeypatch):
    """A run only rewrites a member that did something, so an old long
    summary would stay for good. Reshape rewrites the swarm's and every
    working member's, and leaves each `summary_at` alone so nothing that
    happened since is lost to the next run."""
    conn = sqlstore.open_db()
    conn.execute("UPDATE swarms SET summary = 'A long old paragraph.', summary_at = '2026-09-27T12:00:00'")
    conn.execute("UPDATE swarm_members SET summary = 'Old ' || conv, summary_at = '2026-09-27T12:00:00'")
    conn.commit()
    conn.close()
    with store.mutate("bot_chats/index", {}) as index:
        index["2026-09-27.110000"]["done_at"] = "2026-09-27T12:30:00"
        index["2026-09-27.110000"]["archived"] = "2026-09-27T12:30:00"
    sent = []
    monkeypatch.setattr(observatory, "peer_send", lambda *a, **k: sent.append(a))
    monkeypatch.setattr(swarm_helper, "_call_model", lambda text: (
        {"name": "Renamed", "summary": "Goal: the pond page.", "messages": [
            {"to": "2026-09-27.100000", "text": "hello"}]}, 0.01))
    monkeypatch.setattr(swarm_helper, "_call_session",
                        lambda text: ({"summary": "Now: " + text.split("Current summary: ")[1].split("\n")[0]}, 0.001))
    rewritten, cost, errors = swarm_helper.reshape(swarm)
    assert (rewritten, errors, sent) == (2, [], [])
    conn = sqlstore.open_db()
    swarm_row = conn.execute("SELECT summary, summary_at FROM swarms").fetchone()
    members = dict((conv, (summary, at)) for conv, summary, at in conn.execute(
        "SELECT conv, summary, summary_at FROM swarm_members"))
    conn.close()
    assert swarm_row == ("Goal: the pond page.", "2026-09-27T12:00:00")
    assert members == {
        "2026-09-27.100000": ("Now: Old 2026-09-27.100000", "2026-09-27T12:00:00"),
        "2026-09-27.110000": ("Old 2026-09-27.110000", "2026-09-27T12:00:00")}   # finished: left as it was


# --- Runs that fail, collide or message the wrong session ---------------------

A, B = "2026-09-27.100000", "2026-09-27.110000"


@pytest.fixture
def runs(swarm, monkeypatch):
    """The real _spawn, collecting the runs it would start instead of
    starting them. Each is what `main` would be given."""
    started = []
    monkeypatch.setattr(swarm_helper, "_spawn", _REAL_SPAWN)
    monkeypatch.setattr(swarm_helper, "_detach",
                        lambda swarm_id, args: started.append(["swarm_helper.py", *args]))
    return started


def _entry(conv):
    return store.read("bot_chats/index", {})[conv]


def _log(conv):
    path = store.DATA_DIR / "bot_chats" / f"{conv}.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_a_question_survives_a_failed_run_and_is_answered_by_the_next(swarm, runs, monkeypatch):
    """Through the process entry point, as in production: the model is down,
    then it isn't. The question is asked in the chat once and answered once."""
    helper = swarm_helper.ensure_helper(swarm)
    question = peermail.send(helper, "who has pond.py?", kind="B")

    def down(text):
        raise RuntimeError("model down")
    _fake_model(monkeypatch, {})
    monkeypatch.setattr(swarm_helper, "_call_model", down)
    assert observatory.drain_inbox(helper) is True
    assert swarm_helper.main(runs.pop()) == 1
    assert peermail.get(question["id"])["status"] == "waiting"
    assert runs == []                                   # not retried on the spot

    _fake_model(monkeypatch, {"name": "N", "summary": "S", "messages": [
        {"to": "owner", "text": "the first one does"}]})
    with store.mutate("bot_chats/index", {}) as index:
        index[helper]["mail_retry"]["after"] = "2026-01-01T00:00:00"
    assert observatory.drain_inbox(helper) is True
    assert swarm_helper.main(runs.pop()) == 0
    assert peermail.get(question["id"])["delivered_how"] == "batched"
    assert [e["text"] for e in _log(helper) if e["type"] == "user"] == ["who has pond.py?"]
    assert "the first one does" in json.dumps(_log(helper))
    assert not _entry(helper)["running"] and "mail_retry" not in _entry(helper)


def test_a_question_survives_a_run_that_crashes_or_cannot_start(swarm, runs, monkeypatch):
    helper = swarm_helper.ensure_helper(swarm)
    question = peermail.send(helper, "anyone there?", kind="B")
    monkeypatch.setattr(swarm_helper, "gather", lambda *a: 1 / 0)
    observatory.drain_inbox(helper)
    assert swarm_helper.main(runs.pop()) == 1
    assert peermail.get(question["id"])["status"] == "waiting"

    def no_process(*a):
        raise OSError("too many processes")
    monkeypatch.setattr(swarm_helper, "_detach", no_process)
    assert observatory.drain_inbox(helper, now=True) is False
    assert peermail.get(question["id"])["status"] == "waiting"
    assert not _entry(helper)["running"]


def test_mail_that_arrives_during_a_run_is_answered_as_soon_as_it_ends(swarm, runs, monkeypatch):
    helper = swarm_helper.ensure_helper(swarm)
    _fake_model(monkeypatch, {"name": "N", "summary": "S", "messages": []})
    assert swarm_helper.poke(swarm, "turn") is True
    late = peermail.send(helper, "one more thing", kind="B")
    assert observatory.drain_inbox(helper) is False     # busy
    assert swarm_helper.main(runs.pop()) == 0
    assert runs == [["swarm_helper.py", "run", str(swarm), "message", "--questions", str(late["id"])]]


def test_two_turns_ending_together_start_one_run(swarm, runs, monkeypatch):
    """The second turn saw a free helper just before the first marked it busy;
    it is noted for later rather than run beside the first."""
    helper = swarm_helper.ensure_helper(swarm)
    real, stale_looks = observatory._effective_running, [False]
    assert swarm_helper.poke(swarm, "turn") is True
    monkeypatch.setattr(observatory, "_effective_running", lambda conv, entry: (
        stale_looks.pop() if stale_looks else real(conv, entry)))
    assert swarm_helper.poke(swarm, "turn") is False
    assert len(runs) == 1 and _entry(helper)["helper_pending"] == "turn"


def test_one_helper_that_cannot_start_does_not_stop_the_others(swarm, monkeypatch):
    helper = swarm_helper.ensure_helper(swarm)
    with store.mutate("bot_chats/index", {}) as index:
        index[helper]["helper_pending"] = "turn"
        index["0-broken"] = {"role": "swarm_helper", "swarm_id": 999, "helper_pending": "turn"}
        # The broken one comes first in the tick's walk.
        ordered = {"0-broken": index.pop("0-broken"), **dict(index)}
        index.clear()
        index.update(ordered)
    real = swarm_helper.poke
    monkeypatch.setattr(swarm_helper, "poke", lambda sid, trig: (
        1 / 0 if sid == 999 else real(sid, trig)))
    monkeypatch.setattr(swarm_helper, "watch_retirement", lambda *a: False)
    assert swarm_helper.tick() == 1


def test_it_answers_an_outsider_and_leaves_finished_members_alone(swarm, monkeypatch):
    """A message wakes a session, so one to a finished member would bring it
    back; and whoever asked gets an answer, member or not."""
    sent = []
    monkeypatch.setattr(observatory, "peer_send",
                        lambda frm, to, text, mode="inject": sent.append(to))
    _seed("outsider")
    with store.mutate("bot_chats/index", {}) as index:
        index[B]["done_at"] = "2026-09-27T12:30:00"
    helper = swarm_helper.ensure_helper(swarm)
    question = peermail.send(helper, "is pond.py free?", from_conv="outsider")
    _fake_model(monkeypatch, {"name": "N", "summary": "S", "messages": [
        {"to": "outsider", "text": "yes"}, {"to": A, "text": "heads up"},
        {"to": B, "text": "heads up"}]})
    swarm_helper.run(swarm, "message", [question["id"]])
    assert sent == ["outsider", A]
    # B handed its work on rather than finishing: mail for it reaches whoever took over.
    _seed("successor")
    with store.mutate("bot_chats/index", {}) as index:
        index[B]["continued_by"] = "successor"
    swarm_helper.run(swarm)
    assert sent[2:] == [A, B]


def test_a_run_sees_what_it_already_said_and_what_was_said_while_it_thought(swarm, monkeypatch):
    helper = swarm_helper.ensure_helper(swarm)
    clock = iter(f"2027-01-01T00:00:{n:02d}" for n in range(60))
    monkeypatch.setattr(swarm_helper, "_now", lambda: next(clock))
    monkeypatch.setattr(peermail, "_now", lambda: next(clock))
    peermail.send(A, "you both edit pond.py", from_conv=helper)
    seen = []
    _fake_model(monkeypatch, {"name": "N", "summary": "S", "messages": []})

    def talk_meanwhile(text):
        seen.append(text)
        if len(seen) == 1:
            peermail.send(B, "I moved the heron", from_conv=A)
        return {"name": "N", "summary": "S", "messages": []}, 0.01
    monkeypatch.setattr(swarm_helper, "_call_model", talk_meanwhile)
    swarm_helper.run(swarm)
    swarm_helper.run(swarm)
    assert all("you both edit pond.py" in text for text in seen)
    assert "I moved the heron" not in seen[0] and "I moved the heron" in seen[1]


def test_an_empty_answer_replaces_neither_name_nor_summary(swarm, monkeypatch):
    _fake_model(monkeypatch, {"name": "Pond", "summary": "Goal: the pond.", "messages": []})
    swarm_helper.run(swarm)
    _fake_model(monkeypatch, {"name": " ", "summary": "", "messages": []})
    swarm_helper.run(swarm)
    [card] = swarms.overview()
    assert (card["name"], card["summary"]) == ("Pond", "Goal: the pond.")

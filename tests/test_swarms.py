"""Swarms (swarms.py): who belongs together, and how a swarm keeps its identity.

What these pin: two sessions that had a back-and-forth (three messages, one
at least each way) are a swarm, and a heads-up links no one, thanked or not;
a chain
(a↔b, b↔c) is ONE swarm even though a and c never spoke; a continuation joins
only by talking or sharing files itself, and a handoff alone makes no swarm; a
hub's messages link nobody unless she marks it off; a swarm keeps its
number as it grows; two swarms that get linked become one, the older
absorbing the younger; a swarm nothing holds together any more is dissolved
and its helper archived, as is the helper of an absorbed swarm.

And placements (the room helper's, swarms.place): a placement overrides the
messages sent before it, so it can split a swarm, release a session or move
it between swarms; a message sent after it links again; unplace restores;
a line of work is found whole; helpers' messages never link anyone.

And closing: a swarm with fewer than two members still working is `closed`,
and opens again when a second one works again or a new one joins. And the helper's view: a
member that finished over a day ago drops out of what the helper checks.
"""
from datetime import datetime
import peermail
import store
import swarms


def _seed(*conv_ids, **fields):
    (store.DATA_DIR / "bot_chats").mkdir(parents=True, exist_ok=True)
    with store.mutate("bot_chats/index", {}) as index:
        for cid in conv_ids:
            index[cid] = {"title": f"title {cid}", "lane": "coding", **fields}


def test_groups_are_connected_not_complete():
    found = swarms.groups([("a", "b"), ("b", "c"), ("x", "y"), ("solo", "solo")])
    assert sorted(sorted(g) for g in found) == [["a", "b", "c"], ["x", "y"]]


def test_a_back_and_forth_makes_a_swarm(data_dir):
    _seed("a", "b", "c")
    peermail.send("b", "hi", from_conv="a")
    peermail.send("a", "ok", from_conv="b")
    peermail.send("b", "thanks", from_conv="a")
    live = swarms.sync()
    assert list(live.values()) == [{"a", "b"}]
    assert swarms.swarm_of("c") is None


def test_a_swarm_keeps_its_number_as_it_grows(data_dir):
    _seed("a", "b", "c")
    peermail.send("b", "hi", from_conv="a")
    peermail.send("a", "ok", from_conv="b")
    peermail.send("b", "thanks", from_conv="a")
    [first] = swarms.sync()
    peermail.send("c", "you too", from_conv="b")
    peermail.send("b", "ok", from_conv="c")
    peermail.send("c", "thanks", from_conv="b")
    live = swarms.sync()
    assert live == {first: {"a", "b", "c"}}


def test_linking_two_swarms_merges_them_into_the_older(data_dir):
    _seed("a", "b", "x", "y")
    peermail.send("b", "hi", from_conv="a")
    peermail.send("a", "ok", from_conv="b")
    peermail.send("b", "thanks", from_conv="a")
    [older] = swarms.sync()
    peermail.send("y", "hi", from_conv="x")
    peermail.send("x", "ok", from_conv="y")
    peermail.send("y", "thanks", from_conv="x")
    swarms.sync()
    peermail.send("x", "bridge", from_conv="b")
    peermail.send("b", "ok", from_conv="x")
    peermail.send("x", "thanks", from_conv="b")
    live = swarms.sync()
    assert live == {older: {"a", "b", "x", "y"}}
    assert swarms.swarm_of("y") == older


def test_a_continuation_joins_only_once_it_takes_part_itself(data_dir):
    """Her call: the old session keeps its place; the continuation joins only
    if it connects itself. Silent, it works alone; one answer of its own to
    the peer its parent was talking to brings it in."""
    _seed("a", "b")
    peermail.send("b", "hi", from_conv="a")
    peermail.send("a", "ok", from_conv="b")
    peermail.send("b", "thanks", from_conv="a")
    [swarm_id] = swarms.sync()
    _seed("a2", spawned_from="a", spawned_via="continue")
    assert swarms.sync() == {swarm_id: {"a", "b"}}
    peermail.send("b", "picking this up from a — still on the pond page?", from_conv="a2")
    assert swarms.sync() == {swarm_id: {"a", "b", "a2"}}


def test_a_new_continuation_is_not_pulled_into_its_parents_old_talk(data_dir):
    """Before any swarm is stored: a parent's back-and-forth links the parent
    and its peer, never the silent continuation that took over."""
    _seed("a", "b")
    _seed("a2", spawned_from="a", spawned_via="continue")
    peermail.send("b", "hi", from_conv="a")
    peermail.send("a", "ok", from_conv="b")
    peermail.send("b", "thanks", from_conv="a")
    assert list(swarms.sync().values()) == [{"a", "b"}]
    assert swarms.swarm_of("a2") is None


def test_a_handoff_alone_makes_no_swarm(data_dir):
    _seed("a")
    _seed("a2", spawned_from="a", spawned_via="continue")
    _seed("a3", spawned_from="a2", spawned_via="continue")
    assert swarms.sync() == {}
    assert swarms.swarm_of("a2") is None


def test_a_line_counts_as_one_sender_but_only_the_talkers_join(data_dir):
    """a wrote twice to b, b answered a3 (a's continuation's continuation):
    three messages between the two lines, both ways, so it's a link — between
    the sessions that wrote or were written to (a, b, a3), not a2, which
    said nothing."""
    _seed("a", "b")
    _seed("a2", spawned_from="a", spawned_via="continue")
    _seed("a3", spawned_from="a2", spawned_via="continue")
    peermail.send("b", "hi", from_conv="a")
    peermail.send("b", "and this", from_conv="a")
    peermail.send("a3", "ok", from_conv="b")
    assert list(swarms.sync().values()) == [{"a", "a3", "b"}]


def test_a_stored_handoff_only_swarm_is_dissolved(data_dir):
    import sqlstore
    _seed("a")
    _seed("a2", spawned_from="a", spawned_via="continue")
    _seed("h", role="swarm_helper", swarm_id=1)
    conn = sqlstore.open_db()
    conn.execute("INSERT INTO swarms (id, created_at, updated_at, lane, helper_conv)"
                 " VALUES (1, 'x', 'x', 'coding', 'h')")
    conn.executemany("INSERT INTO swarm_members (swarm_id, conv, joined_at) VALUES (1, ?, 'x')",
                     [("a",), ("a2",)])
    conn.commit()
    conn.close()
    assert swarms.sync() == {}
    assert swarms.swarm_of("a") is None
    assert store.read("bot_chats/index", {})["h"].get("archived")


def test_a_dissolved_swarm_takes_its_closing_summaries_with_it(data_dir):
    """A swarm whose only message was cancelled never was one: its rows go.
    The closing summaries point at the swarm, so they must go first or the
    dissolve fails — and every swarms page with it."""
    import sqlstore
    _seed("a", "b")
    sent = peermail.send("b", "hi", from_conv="a")
    peermail.send("a", "ok", from_conv="b")
    peermail.send("b", "thanks", from_conv="a")
    [swarm_id] = swarms.sync()
    conn = sqlstore.open_db()
    conn.execute("INSERT INTO swarm_closings (swarm_id, at, facts) VALUES (?, 'x', 'facts')",
                 (swarm_id,))
    conn.execute("UPDATE agent_messages SET status = 'cancelled' WHERE id = ?", (sent["id"],))
    conn.commit()
    assert swarms.sync() == {}
    assert conn.execute("SELECT COUNT(*) FROM swarm_closings").fetchone()[0] == 0
    conn.close()


def test_an_absorbed_swarms_helper_is_archived(data_dir):
    _seed("a", "b", "x", "y")
    peermail.send("b", "hi", from_conv="a")
    peermail.send("a", "ok", from_conv="b")
    peermail.send("b", "thanks", from_conv="a")
    [older] = swarms.sync()
    peermail.send("y", "hi", from_conv="x")
    peermail.send("x", "ok", from_conv="y")
    peermail.send("y", "thanks", from_conv="x")
    younger = next(sid for sid in swarms.sync() if sid != older)
    _seed("h_old", role="swarm_helper", swarm_id=older)
    _seed("h_young", role="swarm_helper", swarm_id=younger)
    peermail.send("x", "bridge", from_conv="b")
    peermail.send("b", "ok", from_conv="x")
    peermail.send("x", "thanks", from_conv="b")
    swarms.sync()
    index = store.read("bot_chats/index", {})
    assert not index["h_old"].get("archived")
    assert index["h_young"].get("archived")


def test_overview_counts_members_by_state(data_dir):
    _seed("a", running=True)
    _seed("b", awaiting_input="which one?")
    _seed("c")
    peermail.send("b", "hi", from_conv="a")
    peermail.send("a", "ok", from_conv="b")
    peermail.send("b", "thanks", from_conv="a")
    peermail.send("c", "hi", from_conv="b")
    peermail.send("b", "ok", from_conv="c")
    peermail.send("c", "thanks", from_conv="b")
    [card] = swarms.overview()
    assert card["counts"] == {"working": 1, "silent": 1, "needs_input": 1}
    assert card["lane"] == "coding"
    assert {(link["from"], link["to"]) for link in card["links"]} == {
        ("a", "b"), ("b", "a"), ("b", "c"), ("c", "b")}


def test_overview_names_which_member_continued_which(data_dir):
    _seed("a", "b")
    _seed("a2", spawned_from="a", spawned_via="continue")
    peermail.send("b", "hi", from_conv="a")
    peermail.send("a", "ok", from_conv="b")
    peermail.send("b", "thanks", from_conv="a")
    peermail.send("b", "a2 here, carrying on", from_conv="a2")
    [card] = swarms.overview()
    assert card["continues"] == [{"from": "a", "to": "a2"}]


def test_overview_counts_the_helpers_messages_to_each_member(data_dir):
    _seed("a", "b", "c")
    peermail.send("b", "hi", from_conv="a")
    peermail.send("a", "ok", from_conv="b")
    peermail.send("b", "thanks", from_conv="a")
    [sid] = swarms.sync()
    _seed("h_old", role="swarm_helper", swarm_id=sid, archived="2026-09-27T19:00:00")
    _seed("h", role="swarm_helper", swarm_id=sid)
    peermail.send("a", "status?", from_conv="h_old")
    peermail.send("a", "status?", from_conv="h")
    peermail.send("b", "status?", from_conv="h")
    peermail.send("c", "not a member", from_conv="h")
    [card] = swarms.overview()
    assert card["helper_links"] == [{"to": "a", "messages": 2}, {"to": "b", "messages": 1}]


def test_overview_marks_handed_off_and_archived_members_retired(data_dir):
    _seed("a", "b")
    _seed("c", archived="2026-09-27T19:00:00")
    _seed("a2", spawned_from="a", spawned_via="continue")
    peermail.send("b", "hi", from_conv="a")
    peermail.send("a", "ok", from_conv="b")
    peermail.send("b", "thanks", from_conv="a")
    peermail.send("c", "hi", from_conv="b")
    peermail.send("b", "ok", from_conv="c")
    peermail.send("c", "thanks", from_conv="b")
    [card] = swarms.overview()
    retired = {m["conv"] for m in card["members"] if m["retired"]}
    assert retired == {"a", "c"}


def test_a_handoff_does_not_close_a_swarm_before_the_continuation_joins(data_dir):
    """A member that fills its context hands on to a fresh session, which is
    made a member only at the next sync. In that gap the swarm still has both
    its lines of work: it must not read as retired, or its helper writes a
    closing summary for a swarm that is still working (it happened to a live
    swarm, 14 seconds before the continuation joined)."""
    _seed("a", "b", running=True)
    peermail.send("b", "hi", from_conv="a")
    peermail.send("a", "ok", from_conv="b")
    peermail.send("b", "thanks", from_conv="a")
    [swarm_id] = swarms.sync()
    with store.mutate("bot_chats/index", {}) as index:
        index["a"].update(running=False, continued_by="a2")
        index["a2"] = {"title": "a2", "lane": "coding",
                       "spawned_from": "a", "spawned_via": "continue"}
    assert swarms.overview_members(swarm_id) == ["a", "b"]     # a2 not joined yet
    assert swarms.retired(swarm_id) is False
    # When the continuation finishes too, that line of work is over.
    with store.mutate("bot_chats/index", {}) as index:
        index["a2"]["done_at"] = "2026-09-27T12:00:00"
    assert swarms.retired(swarm_id) is True


def _backdate_pins(conv_ids, at="2000-01-01T00:00:00"):
    """Make placements older than every message, as if they were made long ago."""
    import sqlstore
    conn = sqlstore.open_db()
    conn.executemany("UPDATE swarm_pins SET at = ? WHERE conv = ?", [(at, c) for c in conv_ids])
    conn.commit()
    conn.close()


def _bridged_swarm():
    """a-b and x-y, glued into one swarm by one message b→x."""
    _seed("a", "b", "x", "y")
    peermail.send("b", "hi", from_conv="a")
    peermail.send("a", "ok", from_conv="b")
    peermail.send("b", "thanks", from_conv="a")
    peermail.send("y", "hi", from_conv="x")
    peermail.send("x", "ok", from_conv="y")
    peermail.send("y", "thanks", from_conv="x")
    peermail.send("x", "bridge", from_conv="b")
    peermail.send("b", "ok", from_conv="x")
    peermail.send("x", "thanks", from_conv="b")
    [swarm_id] = swarms.sync()
    return swarm_id


def test_a_placement_overrides_old_messages_and_splits_a_swarm(data_dir):
    old = _bridged_swarm()
    new = swarms.new_swarm("coding")
    swarms.place(["x", "y"], new)
    live = swarms.sync()
    assert live == {old: {"a", "b"}, new: {"x", "y"}}


def test_a_swarm_left_with_one_placed_session_dissolves_and_releases_its_pin(data_dir):
    """Swarm 41: x and y were placed into A, then y was placed with z into B.
    Nothing holds A together any more, and x's placement still pointed at it,
    so deleting A broke the pin's reference and every sync failed. A goes,
    x's placement stays (its old messages still don't link it) with no swarm,
    and B stands. Undoing x's old placement can't point it back at A."""
    import sqlstore
    _seed("x", "y", "z")
    a = swarms.new_swarm("coding")
    swarms.place(["x", "y"], a)
    b = swarms.new_swarm("coding")
    before = swarms.place(["y", "z"], b)
    live = swarms.sync()
    assert live == {b: {"y", "z"}}
    conn = sqlstore.open_db()
    pin = conn.execute("SELECT swarm_id, at FROM swarm_pins WHERE conv = 'x'").fetchone()
    conn.close()
    assert pin[0] is None and pin[1]
    swarms.unplace({"y": before["y"]}, joined=b)
    assert swarms.swarm_of("y") is None


def test_a_message_after_the_placement_links_again(data_dir):
    old = _bridged_swarm()
    new = swarms.new_swarm("coding")
    swarms.place(["x", "y"], new)
    _backdate_pins(["x", "y"])
    peermail.send("x", "back again", from_conv="a")
    peermail.send("a", "ok", from_conv="x")
    peermail.send("x", "thanks", from_conv="a")
    live = swarms.sync()
    assert live == {old: {"a", "b", "x", "y"}}


def test_release_makes_a_session_work_alone(data_dir):
    _seed("a", "b", "c")
    peermail.send("b", "hi", from_conv="a")
    peermail.send("a", "ok", from_conv="b")
    peermail.send("b", "thanks", from_conv="a")
    peermail.send("c", "hi", from_conv="b")
    peermail.send("b", "ok", from_conv="c")
    peermail.send("c", "thanks", from_conv="b")
    [swarm_id] = swarms.sync()
    swarms.place(["c"], None)
    assert swarms.sync() == {swarm_id: {"a", "b"}}
    assert swarms.swarm_of("c") is None


def test_join_moves_a_session_between_swarms(data_dir):
    _seed("a", "b", "x", "y", "z")
    peermail.send("b", "hi", from_conv="a")
    peermail.send("a", "ok", from_conv="b")
    peermail.send("b", "thanks", from_conv="a")
    [first] = swarms.sync()
    peermail.send("y", "hi", from_conv="x")
    peermail.send("x", "ok", from_conv="y")
    peermail.send("y", "thanks", from_conv="x")
    peermail.send("z", "hi", from_conv="y")
    peermail.send("y", "ok", from_conv="z")
    peermail.send("z", "thanks", from_conv="y")
    second = next(sid for sid in swarms.sync() if sid != first)
    swarms.place(["z"], first)
    assert swarms.sync() == {first: {"a", "b", "z"}, second: {"x", "y"}}


def test_unplace_puts_the_old_links_back(data_dir):
    old = _bridged_swarm()
    new = swarms.new_swarm("coding")
    before = swarms.place(["x", "y"], new)
    assert before == {"x": None, "y": None}
    swarms.unplace(before)
    assert swarms.sync() == {old: {"a", "b", "x", "y"}}


def test_a_line_of_work_is_every_continuation_before_and_after(data_dir):
    _seed("a", "other")
    _seed("a2", spawned_from="a", spawned_via="continue")
    _seed("a3", spawned_from="a2", spawned_via="continue")
    index = store.read("bot_chats/index", {})
    assert swarms.line_of_work("a2", index) == {"a", "a2", "a3"}
    assert swarms.line_of_work("other", index) == {"other"}


def test_a_room_helpers_messages_link_nobody(data_dir):
    _seed("a", "b")
    _seed("room", role="room_helper", room="coding")
    peermail.send("a", "you two should talk", from_conv="room")
    peermail.send("b", "you two should talk", from_conv="room")
    assert swarms.sync() == {}


def test_a_swarm_closes_when_every_member_has_finished(data_dir):
    _seed("a", done_at="2026-09-28T09:00:00")
    _seed("b", archived="2026-09-28T09:00:00")
    _seed("h", role="swarm_helper", swarm_id=1)
    peermail.send("b", "hi", from_conv="a")
    peermail.send("a", "ok", from_conv="b")
    peermail.send("b", "thanks", from_conv="a")
    [card] = swarms.overview()
    assert card["closed"] is True


def test_a_closed_swarm_opens_again_when_two_members_work_again(data_dir):
    _seed("a", "b", done_at="2026-09-28T09:00:00")
    peermail.send("b", "hi", from_conv="a")
    peermail.send("a", "ok", from_conv="b")
    peermail.send("b", "thanks", from_conv="a")
    with store.mutate("bot_chats/index", {}) as index:
        index["a"]["running"] = True
    [card] = swarms.overview()
    assert card["closed"] is True                  # one working session isn't a swarm
    with store.mutate("bot_chats/index", {}) as index:
        index["b"]["running"] = True
    [card] = swarms.overview()
    assert card["closed"] is False


def test_a_new_member_opens_a_closed_swarm(data_dir):
    _seed("a", done_at="2026-09-28T09:00:00")
    _seed("b", "c")
    peermail.send("b", "hi", from_conv="a")
    peermail.send("a", "ok", from_conv="b")
    peermail.send("b", "thanks", from_conv="a")
    [swarm_id] = swarms.sync()
    swarms.join(swarm_id, "c")
    [card] = swarms.overview()
    assert card["closed"] is False


def test_a_sync_with_nothing_new_needs_no_write_lock(data_dir, monkeypatch):
    """Every swarms page and every peer message runs sync. When nothing has
    changed it must still answer while another writer holds the lock — it
    used to queue for the lock anyway, and fail after five seconds."""
    import sqlite3
    import sqlstore
    _seed("a", "b")
    peermail.send("b", "hi", from_conv="a")
    peermail.send("a", "ok", from_conv="b")
    peermail.send("b", "thanks", from_conv="a")
    live = swarms.sync()
    real_begin = sqlstore.begin_immediate
    monkeypatch.setattr(sqlstore, "begin_immediate",
                        lambda conn, budget=0.2: real_begin(conn, budget))
    holder = sqlite3.connect(store.DATA_DIR / "exo.db", isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        assert swarms.sync() == live
    finally:
        holder.execute("ROLLBACK")
        holder.close()


def test_the_helper_stops_checking_a_member_a_day_after_it_finished():
    now = datetime(2026, 9, 28, 12, 0, 0)
    index = {
        "old": {"done_at": "2026-09-27T10:00:00", "last_at": "2026-09-27T09:00:00"},
        "fresh": {"archived": "2026-09-28T01:00:00", "last_at": "2026-09-27T09:00:00"},
        "working": {"last_at": "2026-09-01T00:00:00"},
    }
    kept, dropped = swarms.in_helper_view(["old", "fresh", "working"], index, now=now)
    assert (kept, dropped) == (["fresh", "working"], ["old"])


def test_the_helper_never_reads_old_helper_sessions_or_their_handoffs():
    index = {
        "helper": {"role": "swarm_helper", "swarm_id": 1},
        "helper_cont": {"title": "Swarm helper · x (cont.)", "spawned_via": "continue",
                        "spawned_from": "helper"},
        "helper_cont2": {"spawned_via": "continue", "spawned_from": "helper_cont"},
        "worker": {"last_at": "2026-09-28T11:00:00"},
        "worker_cont": {"spawned_via": "continue", "spawned_from": "worker"},
    }
    members = ["helper_cont", "helper_cont2", "worker", "worker_cont"]
    kept, dropped = swarms.in_helper_view(members, index, now=datetime(2026, 9, 28, 12))
    assert (kept, dropped) == (["worker", "worker_cont"], [])


def test_a_heads_up_and_a_thanks_link_nobody_but_a_back_and_forth_does(data_dir):
    """Her rule: a swarm needs a back-and-forth — three messages between two
    sessions, at least one each way. A file heads-up must not pull a session
    into a swarm, answered or not, and neither do many messages nobody
    answered. The answer may come from the session that took over from the
    one written to: they are one line of work."""
    _seed("a", "b", "c")
    _seed("b2", spawned_from="b", spawned_via="continue")
    peermail.send("b", "heads-up: I'm in x.py", from_conv="a")
    for nudge in ("me too", "still here", "anyone?"):
        peermail.send("b", nudge, from_conv="c")
    assert swarms.sync() == {}
    peermail.send("a", "thanks, noted", from_conv="b2")
    assert swarms.sync() == {}
    peermail.send("b2", "which lines are yours?", from_conv="a")
    assert list(swarms.sync().values()) == [{"a", "b", "b2"}]
    assert swarms.swarm_of("c") is None


def test_sessions_that_keep_changing_the_same_files_are_a_swarm_without_a_word(data_dir):
    """Her call: a swarm also forms "if they are continuously working on
    things in the same files". Two shared files link two sessions that never
    messaged; one shared file does not; a continuation that changed none of
    them stays out; and a session released afterwards is not pulled straight
    back by the same files."""
    import sqlstore
    _seed("a", "b", "c")
    _seed("b2", spawned_from="b", spawned_via="continue")

    def both_changed(path, one, other, at="2026-10-08T10:00:00"):
        conn = sqlstore.open_db()
        conn.execute("INSERT INTO file_alerts (at, kind, path, line_a, line_b, conv_a, conv_b)"
                     " VALUES (?, 'same-file', ?, ?, ?, ?, ?)", (at, path, one, other, one, other))
        conn.commit()
        conn.close()

    both_changed("/repo/x.py", "a", "b")
    both_changed("/repo/x.py", "a", "c")
    assert swarms.sync() == {}
    both_changed("/repo/y.py", "a", "b")
    [(swarm_id, members)] = swarms.sync().items()
    assert members == {"a", "b"}
    swarms.place(["b", "b2"], None)
    assert swarms.swarm_of("b") is None and swarm_id not in swarms.sync()


def _talk(one, other):
    """A back-and-forth: one writes, the other answers, one follows up."""
    peermail.send(other, "hi", from_conv=one)
    peermail.send(one, "ok", from_conv=other)
    peermail.send(other, "thanks", from_conv=one)


def _hub_and_pairs():
    """A coordinator h in back-and-forth with five sessions, which otherwise
    pair up a-b and c-d, with e on its own."""
    _seed("h", "a", "b", "c", "d", "e")
    for conv in ("a", "b", "c", "d", "e"):
        _talk("h", conv)
    _talk("a", "b")
    _talk("c", "d")


def test_a_hub_does_not_glue_everyone_it_talks_to_into_one_swarm(data_dir):
    """The swarm that grew to "everything" in a project: one session that
    messages every other one. Its talk links nobody; the real pairs stand."""
    _hub_and_pairs()
    found = sorted(sorted(m) for m in swarms.sync().values())
    assert found == [["a", "b"], ["c", "d"]]
    assert swarms.swarm_of("h") is None and swarms.swarm_of("e") is None


def test_marking_a_hub_off_by_hand_brings_the_old_grouping_back(data_dir):
    _hub_and_pairs()
    swarms.sync()
    assert swarms.mark_hub("h", "off", reason="it really works with all of them") == "auto"
    assert sorted(map(sorted, swarms.sync().values())) == [["a", "b", "c", "d", "e", "h"]]


def test_marking_a_session_a_hub_by_hand_cuts_its_talk(data_dir):
    """Below the count (one partner) a session links normally; marked on, its
    messages link nobody, and back on auto they link again. A hub's shared
    files still count."""
    import sqlstore
    _seed("a", "b", "c")
    _talk("a", "b")
    swarms.mark_hub("a", "on")
    assert swarms.sync() == {}
    for path in ("/repo/x.py", "/repo/y.py"):
        conn = sqlstore.open_db()
        conn.execute("INSERT INTO file_alerts (at, kind, path, line_a, line_b, conv_a, conv_b)"
                     " VALUES ('2026-10-08T10:00:00', 'same-file', ?, 'a', 'c', 'a', 'c')",
                     (path,))
        conn.commit()
        conn.close()
    assert list(swarms.sync().values()) == [{"a", "c"}]
    swarms.mark_hub("a", "auto")
    assert list(swarms.sync().values()) == [{"a", "b", "c"}]

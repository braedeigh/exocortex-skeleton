"""The night crew's day source: what it reads from her day, and what it keeps.

Plain English: in its "day" mode the night crew builds from what she wrote in
her journal yesterday and which pages she used (tools/nightcrew/dayread.py,
scripts/nightcrew_run.py plan_tonight). These tests seed one real day in a
scratch exo.db — her cards, a Keeper card, a deleted card, attention
segments, taps — stub only the planner agent's turn, and check what the
feature promises: the planner sees only her live words, Keeper journaling
time counts as the Journal, whatever the planner writes back is trimmed to
what it was allowed to say, and a nearly-spent allowance skips the night.
"""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json  # noqa: E402

import sqlstore  # noqa: E402
import store  # noqa: E402
from scripts import nightcrew_run as nc  # noqa: E402
from tools.nightcrew import dayread  # noqa: E402
from tools.stream import journaldb  # noqa: E402

DAY = "2026-11-28"
KEEPER_CONV = "2026-11-28.090000"


def _seed_day():
    """One day: two live cards of hers, one Keeper card, one card of hers she
    deleted; 30 min with the Keeper, 5 min on the journal page, 10 min on an
    old renamed Observatory route; three taps."""
    conn = sqlstore.open_db()
    try:
        journaldb.begin_immediate(conn)
        journaldb.insert_card(conn, id=f"{DAY}.0900b", who="B", said_at=f"{DAY} 09:00:00",
                              body="the send button on the observatory is too small")
        journaldb.insert_card(conn, id=f"{DAY}.0905b", who="B", said_at=f"{DAY} 09:05:00",
                              body="I want the todo list to show due dates")
        journaldb.insert_card(conn, id=f"{DAY}.0901k", who="K", said_at=f"{DAY} 09:01:00",
                              body="KEEPER WORDS")
        journaldb.insert_card(conn, id=f"{DAY}.0910b", who="B", said_at=f"{DAY} 09:10:00",
                              body="DELETED WORDS", deleted_at=f"{DAY} 09:11:00",
                              deleted_by="owner")
        conn.execute("INSERT INTO sessions (id, title, bot, lane, is_keeper) VALUES (?, '', 'keeper', 'personal', 1)",
                     (KEEPER_CONV,))
        for tab, conv, start, end in (("observatory", KEEPER_CONV, "09:00", "09:30"),
                                      ("journal", None, "10:00", "10:05"),
                                      ("bots", None, "11:00", "11:10")):
            conn.execute("INSERT INTO attention_segments (tab, conv, started, ended, day) VALUES (?, ?, ?, ?, ?)",
                         (tab, conv, f"{DAY}T{start}:00", f"{DAY}T{end}:00", DAY))
        for tab, control in (("todos", "card-edit"), ("todos", "card-edit"), ("journal", "send")):
            conn.execute("INSERT INTO ui_events (kind, tab, conv, control, at, day) VALUES ('click', ?, NULL, ?, ?, ?)",
                         (tab, control, f"{DAY}T12:00:00.000", DAY))
        conn.execute("COMMIT")
    finally:
        conn.close()


def test_the_planner_sees_only_her_live_words_and_keeper_time_counts_as_journal(data_dir):
    _seed_day()
    conn = sqlstore.open_db()
    try:
        cards = dayread.her_cards(conn, DAY)
        summary = dayread.usage_summary(conn, DAY)
    finally:
        conn.close()
    assert [c["id"] for c in cards] == [f"{DAY}.0900b", f"{DAY}.0905b"]
    # 30 min with the Keeper + 5 on the journal page; the renamed route folds
    # into the Observatory.
    assert summary["day"]["journal"] == {"minutes": 35, "taps": 1}
    assert summary["day"]["observatory"]["minutes"] == 10
    assert summary["day"]["todos"] == {"minutes": 0, "taps": 2}
    brief = dayread.planner_brief(DAY, cards, summary, "/tmp/room", "/skel")
    assert "too small" in brief and "KEEPER WORDS" not in brief and "DELETED WORDS" not in brief


def _planner_writes(monkeypatch, payload):
    """Stand in for the planner's walled turn: it writes `payload` as
    requests.json into the room it was given, as the real one would."""
    seen = {}

    def turn(title, brief, room, tools):
        seen["brief"], seen["tools"] = brief, tools
        (room / dayread.REQUESTS_FILE).write_text(json.dumps(payload))
        return "conv-plan", 0.4, "picked two", None
    monkeypatch.setattr(nc, "walled_turn", turn)
    # The scratch room goes under the test's own data folder, not /tmp.
    monkeypatch.setattr(nc, "WORKTREE_ROOT", store.DATA_DIR)
    return seen


def test_what_the_planner_writes_is_trimmed_to_what_it_may_say(data_dir, monkeypatch):
    _seed_day()
    seen = _planner_writes(monkeypatch, {"requests": [
        {"change": "Make the send button bigger", "cards": [f"{DAY}.0900b"]},
        {"change": "Invented want", "cards": ["2026-01-01.0000b"]},       # never shown
        {"change": "Show due dates on todos", "cards": [f"{DAY}.0905b"]},
        {"change": "A third change", "cards": [f"{DAY}.0905b"]},          # over the limit
        {"change": "Built from the Keeper", "cards": [f"{DAY}.0901k"]},   # not hers
    ]})
    rows, cost, card = nc.plan_tonight(DAY)
    assert card is None and cost == 0.4
    assert [r["request"] for r in rows] == ["Make the send button bigger", "Show due dates on todos"]
    # Her words on the row come from the card itself, not the planner.
    assert rows[0]["quotes"] == [{"card": f"{DAY}.0900b",
                                  "text": "the send button on the observatory is too small"}]
    assert rows[0]["source"] == "day" and "too small" in rows[0]["text"]
    assert "Bash" not in seen["tools"] and "Edit" not in seen["tools"]
    # The scratch room is gone afterwards.
    assert not list(store.DATA_DIR.glob("nightcrew-plan-*"))


def test_cards_already_built_from_are_not_proposed_again(data_dir, monkeypatch):
    _seed_day()
    store.write("night_runs.json", {"runs": [
        {"id": "r-old", "status": "reverted", "source_cards": [f"{DAY}.0900b"], "dismissed": True}]})
    _planner_writes(monkeypatch, {"requests": [
        {"change": "Make the send button bigger", "cards": [f"{DAY}.0900b"]}]})
    rows, _cost, _card = nc.plan_tonight(DAY)
    assert rows == []


def test_a_day_without_her_cards_runs_no_planner(data_dir, monkeypatch):
    monkeypatch.setattr(nc, "walled_turn", lambda *a: (_ for _ in ()).throw(AssertionError("ran")))
    assert nc.plan_tonight(DAY) == ([], 0.0, None)


def test_a_missing_sandbox_token_leaves_one_plain_card(data_dir, monkeypatch):
    _seed_day()
    monkeypatch.setattr(nc, "WORKTREE_ROOT", store.DATA_DIR)

    def refused(*a):
        raise nc.fairywall.NoWall("no token")
    monkeypatch.setattr(nc, "walled_turn", refused)
    monkeypatch.setattr(nc.fairywall, "available", lambda: True)
    rows, _cost, card = nc.plan_tonight(DAY)
    assert rows == [] and card["status"] == "failed"
    assert "sandbox login token" in card["reason"] and "fairy_token.py" in card["reason"]


def test_a_nearly_spent_allowance_skips_the_night(data_dir, monkeypatch):
    store.write("scheduled_runs.json", {"runs": [
        {"id": "nightcrew", "enabled": True, "source": "day"}]})
    monkeypatch.setattr(nc, "sweep_old_branches", lambda: None)
    monkeypatch.setattr(nc.usage_ledger, "usage_snapshot", lambda: {"session_pct": 20, "week_pct": 85})
    monkeypatch.setattr(nc, "plan_tonight", lambda day: (_ for _ in ()).throw(AssertionError("planned")))
    assert nc.main() == 0
    row = store.read("scheduled_runs.json", {})["runs"][0]
    assert row["last_status"] == "skipped" and "85%" in row["last_detail"]
    assert store.read("night_runs.json", {"runs": []})["runs"] == []


def test_only_the_weekly_gauge_can_skip_a_night():
    """Her call: a full 5-hour window refills before morning and never skips;
    the week at 80% does; an unreadable gauge never switches the crew off."""
    assert dayread.allowance_says_skip({})[0] is False
    assert dayread.allowance_says_skip({"session_pct": 99, "week_pct": 40})[0] is False
    assert dayread.allowance_says_skip({"session_pct": 10, "week_pct": 80})[0] is True


def test_aliases_match_the_usage_page():
    """dayread folds renamed routes the same way the Terrain usage page does;
    the two tables must not drift apart."""
    ts = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "frontend/src/features/terrain/usageRanking.ts")).read()
    block = ts[ts.index("export const ALIASES"):ts.index("};", ts.index("export const ALIASES"))]
    for old, new in dayread.ALIASES.items():
        assert (f"{old}: '{new}'" in block) or (f"'{old}': '{new}'" in block)

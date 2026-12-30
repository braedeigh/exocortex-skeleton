"""scripts/journal_backfill.py — copying the hand-written days from before the
cards into cards, without touching the pages.

One made-up old page and two made-up chat transcripts (a journaling chat and a
build chat) go through the whole road: stage, check, load. Then the page is
shown to survive the engine redrawing, tagging and deleting on its day.
"""
import importlib.util
import io
import json
import sqlite3
import time
from pathlib import Path

import pytest

import store

SKELETON = Path(__file__).resolve().parents[1]

PAGE = """# 2026-02-10

`B = Owner | K = Keeper`

Tuesday.

---

B: woke up early and made coffee with [[Robin]]

B: the [[Robin|landlord]] says the sink is fixed
*(Noted: third time this month.)*

K: *How did that land?*

*[2:15 PM]*

B: lab ran late, the gels failed again

B: a line I typed somewhere the chats don't reach

B: *(Screenshot of the lease. `build/uploads/20260210_160000_IMG_1.png`)*

Rent: 900
Due: the first
"""


def _utc(stamp):
    return stamp.replace(" ", "T") + ".000Z"


def _transcript(path, messages):
    """A Claude Code transcript: one JSON line per message she typed, with a
    tool result and a harness note mixed in, as real ones have."""
    lines = []
    for stamp, text in messages:
        lines.append({"type": "user", "timestamp": _utc(stamp), "message": {"content": text}})
        lines.append({"type": "user", "timestamp": _utc(stamp), "message": {"content": [
            {"type": "tool_result", "content": "ok"}]}})
        lines.append({"type": "assistant", "timestamp": _utc(stamp),
                      "message": {"content": [{"type": "text", "text": "noted"}]}})
    lines.append({"type": "user", "timestamp": _utc("2026-02-10 23:00:00"),
                  "message": {"content": "<system-reminder>not her</system-reminder>"}})
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n")


@pytest.fixture
def backfill(data_dir, tmp_path, monkeypatch):
    # Local time is UTC here, so the chat's stamps are the cards' times.
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    content = tmp_path / "content"
    (content / "Journal" / "Daily").mkdir(parents=True)
    (content / "Journal" / "Daily" / "2026-02-10.md").write_text(PAGE)
    monkeypatch.setattr(store, "CONTENT_DIR", content)
    monkeypatch.setenv("TULKU_STREAM_ROOT", str(content))
    projects = tmp_path / "projects"
    (projects / "keeper").mkdir(parents=True)
    (projects / "build").mkdir()
    _transcript(projects / "keeper" / "journal-chat.jsonl", [
        ("2026-02-10 07:05:00", "woke up early and made coffee with Robin"),
        ("2026-02-10 07:30:00", "the landlord says the sink is fixed"),
        ("2026-02-10 09:00:00", "Feeling scared about the move"),
        ("2026-02-10 14:20:00", "lab ran late, the gels failed again"),
        ("2026-02-10 16:00:00", "[uploaded: /x/uploads/20260210_160000_IMG_1.png]"),
        ("2026-02-10 18:00:00", "/endsession"),
    ])
    _transcript(projects / "build" / "build-chat.jsonl", [
        ("2026-02-10 11:00:00", "fix the css on the journal page"),
    ])
    spec = importlib.util.spec_from_file_location(
        "journal_backfill", SKELETON / "scripts" / "journal_backfill.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # One card already in the pool: the cutover day. Everything before it is old.
    conn = module.journaldb.connect(module.stream.db_path())
    module.journaldb.insert_card(conn, id="2026-03-01.0900b", who="B",
                                 said_at="2026-03-01 09:00:00", body="first real card",
                                 saved_at="2026-03-01 09:00:00")
    conn.close()
    yield module, projects, content
    time.tzset()


def _rows(module):
    conn = sqlite3.connect(str(module.stream.db_path()))
    try:
        return conn.execute("SELECT id, said_at, door, session, body FROM cards"
                            " WHERE day < '2026-03-01' ORDER BY said_at, id").fetchall()
    finally:
        conn.close()


def test_an_old_day_becomes_her_cards_with_only_the_time_each_line_has(backfill):
    module, projects, content = backfill
    module.stage(project_dirs=[projects / "keeper", projects / "build"])
    staged = json.loads((store.DATA_DIR / "journal_backfill" / "days" / "2026-02-10.json").read_text())
    cards = {card["body"].splitlines()[0]: card for card in staged["cards"]}

    # A page line her chat holds: her typed words (no Keeper brackets) and the exact time.
    assert cards["woke up early and made coffee with Robin"]["said_at"] == "2026-02-10 07:05:00"
    assert cards["the landlord says the sink is fixed"]["clock"] == "exact"
    # A line the chats don't reach: the page's words, placed about after the clock mark.
    unseen = cards["a line I typed somewhere the chats don't reach"]
    assert unseen["clock"] == "about" and unseen["said_at"] > "2026-02-10 14:20:00"
    # A photo message pairs with the page line naming its file and keeps the Keeper's reading.
    photo = next(card for card in staged["cards"] if "IMG_1.png" in card["body"])
    assert photo["clock"] == "exact" and "Rent: 900" in photo["body"]
    # A message from the journaling chat the page never kept is a card too.
    assert cards["Feeling scared about the move"]["flags"] == ["not-on-page"]
    # Never: the Keeper's lines and asides, the build chat, slash commands, harness text.
    bodies = "\n".join(card["body"] for card in staged["cards"])
    for absent in ("How did that land", "third time this month", "fix the css",
                   "/endsession", "not her"):
        assert absent not in bodies
    assert len(staged["cards"]) == 6


def test_a_page_with_no_chat_and_no_clock_marks_gets_dates_only_in_page_order(backfill):
    module, projects, content = backfill
    (content / "Journal" / "Daily" / "2026-02-05.md").write_text(
        "# 2026-02-05\n\nB: first thing\n\nB: second thing\n")
    module.stage(project_dirs=[projects / "keeper"])
    staged = json.loads((store.DATA_DIR / "journal_backfill" / "days" / "2026-02-05.json").read_text())
    assert [(card["body"], card["clock"]) for card in staged["cards"]] == [
        ("first thing", "none"), ("second thing", "none")]


def test_nothing_loads_until_a_day_is_checked_and_the_page_is_never_touched(backfill):
    module, projects, content = backfill
    page = content / "Journal" / "Daily" / "2026-02-10.md"
    module.stage(project_dirs=[projects / "keeper"])
    assert module.load(days=["2026-02-10"]) == 0
    assert _rows(module) == []

    module.drop("2026-02-10", 3, why="not a journal line")
    module.mark_ok("2026-02-10", by="checker")
    assert module.load(checked=True) == 1
    rows = _rows(module)
    assert len(rows) == 5
    assert {row[2] for row in rows} == {"backfill", "backfill-page"}
    assert rows[0][0] == "2026-02-10.0705b" and rows[0][3] == "journal-chat"
    # Loading twice adds nothing, and a loaded day can't be re-staged.
    assert module.load(checked=True) == 0
    module.stage(project_dirs=[projects / "keeper"], force=True)
    assert len(_rows(module)) == 5

    # The engine leaves the hand-written page alone whatever happens on its day.
    stream = module.stream
    stream.render_all()
    stream.add_tags(rows[0][0], ["robin"])
    for row in rows:
        stream.delete_card(row[0])
    assert page.read_text() == PAGE
    assert not any("2026-02-10" in message for message in stream.validate()[1])


def test_queued_messages_split_lines_and_keeper_commands_come_out_right(backfill):
    """Three ways a day went wrong at first staging: a message she sent while
    the Keeper was still answering was missed (it isn't an ordinary `user`
    line), a message the Keeper wrote as two page lines became two guessed
    cards plus a third from the chat, and "Journal start" / "End session"
    became cards."""
    module, projects, content = backfill
    (content / "Journal" / "Daily" / "2026-02-12.md").write_text(
        "# 2026-02-12\n\nB: Journal start\n\nB: terrified\n\n"
        "B: My long covid flare will just get worse\n\nK: *I hear you.*\n\n"
        "B: I'm down to cut everything but that\n")
    queued = "I’m down to cut everything but that"
    records = [
        {"type": "user", "timestamp": _utc("2026-02-12 08:00:00"), "message": {"content": "Journal start"}},
        {"type": "user", "timestamp": _utc("2026-02-12 08:01:00"),
         "message": {"content": "terrifiedMy long covid flare will just get worse"}},
        # Sent mid-answer: pressed enter at 08:05, delivered at 08:06, and
        # once echoed back as an ordinary line.
        {"type": "queue-operation", "operation": "enqueue", "timestamp": _utc("2026-02-12 08:05:00"),
         "content": queued},
        {"type": "queue-operation", "operation": "remove", "timestamp": _utc("2026-02-12 08:06:00")},
        {"type": "attachment", "timestamp": _utc("2026-02-12 08:06:00"),
         "attachment": {"type": "queued_command", "prompt": queued, "commandMode": "prompt"}},
        {"type": "user", "timestamp": _utc("2026-02-12 08:10:00"), "message": {"content": queued}},
        {"type": "user", "timestamp": _utc("2026-02-12 08:20:00"),
         "message": {"content": "I want to end session drama with Robin"}},
        {"type": "user", "timestamp": _utc("2026-02-12 08:30:00"), "message": {"content": "End session ttyl"}},
    ]
    (projects / "keeper" / "queued-chat.jsonl").write_text(
        "\n".join(json.dumps(record) for record in records) + "\n")
    module.stage(project_dirs=[projects / "keeper"])
    staged = json.loads((store.DATA_DIR / "journal_backfill" / "days" / "2026-02-12.json").read_text())

    assert [(card["said_at"][11:], card["clock"], card["body"], card["page_lines"])
            for card in staged["cards"]] == [
        ("08:01:00", "exact", "terrifiedMy long covid flare will just get worse", [5, 7]),
        ("08:05:00", "exact", queued, [11]),
        # A sentence that only mentions ending a session is still hers.
        ("08:20:00", "exact", "I want to end session drama with Robin", []),
    ]
    assert module.audit(days=["2026-02-12"]) == 0


def test_a_page_only_line_loses_the_keepers_tags_and_notes_but_keeps_her_words(backfill):
    """On the oldest pages the Keeper wrote its tags and its own italic notes
    into her lines. A card keeps her words only; a line that was all Keeper
    is set aside (it stays on the page), and a note copying out a screenshot
    she showed is kept, as a photo card keeps the Keeper's reading."""
    module, projects, content = backfill
    (content / "Journal" / "Daily" / "2026-02-14.md").write_text(
        "# 2026-02-14\n\nB: felt fine this morning #health #pattern\n\n"
        "B: *(spent the morning working on the app)*\n\nB: :(\n\n"
        "B: it went well *(the meeting)* honestly\n\n"
        "B: ugh *(screenshot — Robin texted: \"running late\")*\n")
    module.stage(project_dirs=[projects / "keeper"])
    staged = json.loads((store.DATA_DIR / "journal_backfill" / "days" / "2026-02-14.json").read_text())
    assert [card["body"] for card in staged["cards"]] == [
        "felt fine this morning", ":(", "it went well honestly",
        "ugh *(screenshot — Robin texted: \"running late\")*"]
    assert [card["page_line"] for card in staged["dropped"]] == [5]
    # The set-aside line is accounted for, so the audit doesn't call it lost
    # (it only asks about the very short ":(").
    report = io.StringIO()
    assert module.audit(days=["2026-02-14"], out=report) == 1
    assert "made no card" not in report.getvalue()

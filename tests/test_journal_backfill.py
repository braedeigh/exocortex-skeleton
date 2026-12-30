"""scripts/journal_backfill.py — copying the hand-written days from before the
cards into cards, without touching the pages.

One made-up old page and two made-up chat transcripts (a journaling chat and a
build chat) go through the whole road: stage, check, load. Then the page is
shown to survive the engine redrawing, tagging and deleting on its day.
"""
import importlib.util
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

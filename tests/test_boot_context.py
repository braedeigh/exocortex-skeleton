"""The Keeper's boot package (scripts/boot_context.py).

Each test builds a tiny fake vault in tmp_path and points the store at it, so
nothing here reads real journal files.
"""
import json
from datetime import date

import pytest

import store
from scripts import boot_context


@pytest.fixture
def vault(data_dir, tmp_path, monkeypatch):
    content = tmp_path / "content"
    (content / "Journal" / "Daily").mkdir(parents=True)
    monkeypatch.setattr(store, "CONTENT_DIR", content)
    return content


def _manifest(data_dir, manifest):
    (data_dir / "keeper_boot.json").write_text(json.dumps(manifest))


def test_named_files_come_in_manifest_order(vault, data_dir):
    (vault / "A.md").write_text("alpha rules")
    (vault / "B.md").write_text("beta rules")
    _manifest(data_dir, {"sections": [{"title": "Rules", "files": ["B.md", "A.md"]}]})
    out = boot_context.build(date(2026, 9, 25))
    assert out.index("beta rules") < out.index("alpha rules")


def test_last_n_takes_the_newest_files_oldest_first(vault, data_dir):
    daily = vault / "Journal" / "Daily"
    for day in ("2026-09-20", "2026-09-21", "2026-09-22"):
        (daily / f"{day}.md").write_text(f"entry {day}")
    _manifest(data_dir, {"sections": [{"dir": "Journal/Daily", "glob": "*.md", "last": 2}]})
    out = boot_context.build(date(2026, 9, 25))
    assert "entry 2026-09-20" not in out
    assert out.index("entry 2026-09-21") < out.index("entry 2026-09-22")


def test_numbered_names_sort_as_numbers(vault, data_dir):
    diary = vault / "diary"
    diary.mkdir()
    (diary / "99-old.md").write_text("old keeper")
    (diary / "205-new.md").write_text("new keeper")
    _manifest(data_dir, {"sections": [{"dir": "diary", "glob": "[0-9]*.md", "last": 1}]})
    out = boot_context.build(date(2026, 9, 25))
    assert "new keeper" in out and "old keeper" not in out


def test_long_files_are_cut_with_a_pointer_to_the_rest(vault, data_dir):
    (vault / "Big.md").write_text("x" * 500)
    _manifest(data_dir, {"sections": [{"files": ["Big.md"], "max_chars": 100}]})
    out = boot_context.build(date(2026, 9, 25))
    assert "cut at 100 characters" in out
    assert "x" * 101 not in out


def test_weekday_sections_only_appear_on_their_day(vault, data_dir):
    (vault / "SUNDAY.md").write_text("sunday passes")
    _manifest(data_dir, {"sections": [{"files": ["SUNDAY.md"], "weekday": "sunday"}]})
    assert "sunday passes" not in boot_context.build(date(2026, 9, 25))   # a Friday
    assert "sunday passes" in boot_context.build(date(2026, 9, 27))       # a Sunday


def test_missing_file_is_named_not_dropped(vault, data_dir):
    _manifest(data_dir, {"sections": [{"files": ["Nope.md"]}]})
    out = boot_context.build(date(2026, 9, 25))
    assert "Nope.md" in out and "missing" in out


def test_no_manifest_falls_back_to_the_default_and_says_so(vault, data_dir):
    (vault / "CLAUDE.md").write_text("seed keeper")
    out = boot_context.build(date(2026, 9, 25))
    assert "seed keeper" in out and "built-in default" in out


def test_broken_manifest_falls_back_instead_of_crashing(vault, data_dir):
    (data_dir / "keeper_boot.json").write_text("{not json")
    out = boot_context.build(date(2026, 9, 25))
    assert "unreadable" in out


def test_package_says_the_keeper_may_read_beyond_it(vault, data_dir):
    out = boot_context.build(date(2026, 9, 25))
    assert "not your" in out and "boundary" in out


def test_coming_up_is_the_last_section(vault, data_dir):
    import comingup
    comingup.add_item({"title": "Festival", "date": "2026-10-02"}, "manual")
    (vault / "CLAUDE.md").write_text("rules")
    out = boot_context.build(date(2026, 9, 25))
    assert out.rindex("## Coming up") > out.index("rules")
    assert "Festival" in out


def test_manifest_root_is_relative_to_the_data_dir(data_dir, tmp_path, monkeypatch):
    elsewhere = tmp_path / "vault-content"
    elsewhere.mkdir()
    (elsewhere / "R.md").write_text("rooted file")
    monkeypatch.setattr(store, "CONTENT_DIR", tmp_path / "wrong")
    _manifest(data_dir, {"root": "vault-content", "sections": [{"files": ["R.md"]}]})
    # data_dir IS tmp_path here, so root "vault-content" resolves beside it
    assert "rooted file" in boot_context.build(date(2026, 9, 25))


# --- Journal days from the cards in the database ------------------------------

def _card(conn, card_id, body, who="B", kind="line"):
    from journal_seed import seed_card
    seed_card(conn, card_id, body, who=who, kind=kind)


@pytest.fixture
def journal(vault, data_dir):
    """Three days of cards, and a manifest that loads the days from them."""
    import sqlstore
    conn = sqlstore.open_db()
    _card(conn, "2026-09-22.0900b", "an old day " + "x" * 300)
    _card(conn, "2026-09-23.0800k", "A quiet Wednesday. Keeper: Fen", who="K", kind="context")
    _card(conn, "2026-09-23.0900k", "How did you sleep?", who="K")
    _card(conn, "2026-09-23.0901b", "Badly, the neighbour was drilling")
    _card(conn, "2026-09-23.1200s", "Reminder: dentist at three", who="S")
    _card(conn, "2026-09-24.1000b", "Feeling better today")
    conn.commit()
    conn.close()
    _manifest(data_dir, {"sections": [
        {"title": "Days", "cards": True, "min_days": 2, "budget_chars": 400,
         "dir": "Journal/Daily", "glob": "*.md", "last": 2}]})
    return vault


def test_days_come_from_the_cards_with_ids_and_every_speaker_in_order(journal):
    out, cards = boot_context.build_package(date(2026, 9, 25))
    # The context line heads the day; the Keeper's question, her answer and
    # the system reminder follow in time order, each named by its card id.
    assert out.index("A quiet Wednesday") < out.index("K [0900k]: *How did you sleep?*") \
        < out.index("B [0901b]: Badly, the neighbour") < out.index("S [1200s]: Reminder: dentist") \
        < out.index("B [1000b]: Feeling better today")
    # The budget stops the walk at two days, and what was loaded is reported.
    assert "an old day" not in out
    assert [card["id"] for card in cards] == [
        "2026-09-23.0800k", "2026-09-23.0900k", "2026-09-23.0901b", "2026-09-23.1200s",
        "2026-09-24.1000b"]


def test_a_card_recorded_a_minute_ago_is_in_the_package(journal, monkeypatch):
    # The journal engine writes the row the moment it's said; the boot reads
    # the same table, so nothing has to sync in between.
    from datetime import datetime
    from tools.stream import stream
    monkeypatch.setenv("TULKU_STREAM_ROOT", str(journal))
    stream.record(who="B", body="still awake at midnight", ts=datetime(2026, 9, 24, 23, 50))
    assert "B [2350b]: still awake at midnight" in boot_context.build(date(2026, 9, 25))


def test_with_no_cards_in_the_database_the_day_files_are_used(vault, data_dir):
    (vault / "Journal" / "Daily" / "2026-09-24.md").write_text("the day as a file")
    _manifest(data_dir, {"sections": [
        {"title": "Days", "cards": True, "dir": "Journal/Daily", "glob": "*.md", "last": 2}]})
    out, cards = boot_context.build_package(date(2026, 9, 25))
    assert "the day as a file" in out and cards == []


def test_pages_loaded_through_the_database_follow_their_files(vault, data_dir):
    weekly = vault / "Journal" / "Weekly"
    weekly.mkdir()
    for week in ("W37", "W38", "W39"):
        (weekly / f"2026-{week}.md").write_text(f"summary of {week}")
    _manifest(data_dir, {"sections": [
        {"dir": "Journal/Weekly", "glob": "*.md", "last": 2, "source": "database"}]})
    out = boot_context.build(date(2026, 9, 25))
    assert "summary of W37" not in out
    assert out.index("summary of W38") < out.index("summary of W39")
    # The file is still what gets edited; the next package has the new words,
    # and a file that is deleted drops out.
    (weekly / "2026-W39.md").write_text("W39, rewritten")
    (weekly / "2026-W38.md").unlink()
    out = boot_context.build(date(2026, 9, 25))
    assert "W39, rewritten" in out and "summary of W38" not in out and "summary of W37" in out


def test_what_the_wake_loaded_is_not_loaded_again_when_she_names_someone(
        journal, data_dir, monkeypatch):
    """The whole point: boot the Keeper, then name a person whose cards the
    boot already held. The pack reaches past them."""
    import importlib.util
    from pathlib import Path

    import loadrecord
    import sqlstore
    from routes import observatory

    spec = importlib.util.spec_from_file_location(
        "mention_context", Path(boot_context.__file__).resolve().parents[1]
        / "tools" / "mention_context.py")
    mention_context = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mention_context)

    (journal / "people").mkdir()
    (journal / "Threads").mkdir()
    (journal / "people" / "sam.md").write_text("# Sam\n\nA made-up neighbour.\n")
    conn = sqlstore.open_db()
    _card(conn, "2026-06-01.0900b", "Sam lent me a ladder back in June")
    _card(conn, "2026-09-24.1100b", "Sam was drilling again this morning")
    conn.commit()
    conn.close()
    (data_dir / "bot_chats").mkdir(exist_ok=True)
    monkeypatch.setattr(boot_context, "date", type("Fixed", (date,), {
        "today": classmethod(lambda cls: date(2026, 9, 25))}))

    assert observatory.attach_boot_package("conv-7")
    assert "2026-09-24.1100b" in loadrecord.read("conv-7")["cards"]
    monkeypatch.setenv("EXOCORTEX_CONV_ID", "conv-7")
    reply = mention_context.run({"prompt": "Sam knocked on my door", "session_id": "s"})
    pack = reply["hookSpecificOutput"]["additionalContext"]
    assert "ladder back in June" in pack and "drilling again" not in pack
    conn = sqlstore.open_db()
    rows = conn.execute("SELECT source, slug, outcome, cards, skipped FROM context_loads"
                        " ORDER BY id").fetchall()
    conn.close()
    assert [tuple(row) for row in rows] == [
        ("boot", None, "loaded", 6, 0), ("mention", "sam", "loaded", 1, 1)]


# --- The journal, each week held once ------------------------------------------

def _journal_manifest(data_dir):
    _manifest(data_dir, {"sections": [
        {"title": "Journal", "journal": True, "weekly_dir": "Journal/Weekly",
         "monthly_dir": "Journal/Monthly", "months": 6,
         "dir": "Journal/Daily", "glob": "*.md", "last": 14}]})


def test_every_wake_holds_each_day_once_from_the_oldest_weekly_to_today(vault, data_dir):
    """Walk every 3 AM wake across six weeks — Mondays, Sundays, a month
    boundary, a week whose summary is written a week late, and monthly
    paragraphs arriving on the 8th — and read the
    package the way the Keeper would: which days it holds card by card, which
    weeks as summaries, which months as paragraphs. Every day from the oldest
    week held to today must be held exactly once, and the months loaded must
    end where the weeks begin, with nothing left out between."""
    import re as regex
    from datetime import timedelta

    import sqlstore

    start, end = date(2026, 9, 1), date(2026, 12, 13)
    conn = sqlstore.open_db()
    day = start
    while day <= end:
        _card(conn, f"{day.isoformat()}.0900b", f"marker-day {day.isoformat()}")
        day += timedelta(days=1)
    conn.commit()
    conn.close()
    weekly, monthly = vault / "Journal" / "Weekly", vault / "Journal" / "Monthly"
    weekly.mkdir()
    monthly.mkdir()
    late_week = date(2026, 11, 16)                    # its summary lands Dec 7, not Nov 23
    _journal_manifest(data_dir)

    def write_monthlies_due_by(wake):
        """A month's paragraph is written on the 8th of the month after."""
        for key, due in (("2026-08", date(2026, 9, 8)), ("2026-09", date(2026, 10, 8)),
                         ("2026-10", date(2026, 11, 8)), ("2026-11", date(2026, 12, 8))):
            if due < wake:
                (monthly / f"{key}.md").write_text(f"marker-month {key}")

    def write_weeklies_due_by(wake):
        """A week's summary is written the Monday after it, after the wake (as
        the housekeeper does at 4 AM) — except the late one, two weeks on."""
        monday = date(2026, 8, 31)
        while monday + timedelta(days=7) < wake:
            due = monday + timedelta(days=21 if monday == late_week else 7)
            year, week, _ = monday.isocalendar()
            if due < wake:
                (weekly / f"{year}-W{week:02d}.md").write_text(f"marker-week {monday.isoformat()}")
            monday += timedelta(days=7)

    wake = date(2026, 11, 2)
    saw_late_as_days = saw_late_as_week = False
    saw_october_as_weeks = saw_october_as_paragraph = False
    while wake <= end:
        write_weeklies_due_by(wake)
        write_monthlies_due_by(wake)
        out, cards = boot_context.build_package(wake)
        held = {}
        for found in regex.findall(r"marker-day (\S+)", out):
            held.setdefault(found, []).append("day")
        for found in regex.findall(r"marker-week (\S+)", out):
            monday = date.fromisoformat(found)
            for offset in range(7):
                held.setdefault((monday + timedelta(days=offset)).isoformat(), []).append("week")
        oldest = date.fromisoformat(min(held))
        expected = [(oldest + timedelta(days=n)).isoformat()
                    for n in range((wake - oldest).days + 1)]
        assert sorted(held) == expected, f"wake {wake}: a hole in what is held"
        assert all(len(kinds) == 1 for kinds in held.values()), f"wake {wake}: a day held twice"
        # This week and last week are always days: 8 on a Monday, 14 on a Sunday.
        this_monday = wake - timedelta(days=wake.weekday())
        days = [d for d, kinds in held.items() if kinds == ["day"]
                and date.fromisoformat(d) >= this_monday - timedelta(days=7)]
        assert len(days) == wake.weekday() + 8
        # Weeklies: at most this month and last month, and every week of
        # last month is held until its paragraph is written.
        last_month_start = (wake.replace(day=1) - timedelta(days=1)).replace(day=1)
        for found in regex.findall(r"marker-week (\S+)", out):
            assert date.fromisoformat(found) + timedelta(days=6) >= last_month_start
        months = regex.findall(r"marker-month (\S+)", out)
        last_key = last_month_start.isoformat()[:7]
        if last_key not in months:
            assert oldest <= last_month_start
        # The months start right where the weeks end, with no gap.
        assert months and boot_context._month_end(max(months)) >= oldest - timedelta(days=1)
        assert boot_context._month_end(max(months)) < oldest + timedelta(days=7)
        if "marker-month 2026-10" in out:
            saw_october_as_paragraph = True
        elif wake.month == 11:
            saw_october_as_weeks = True
        if "marker-day 2026-11-16" in out and wake >= date(2026, 12, 1):
            saw_late_as_days = True
        if "marker-week 2026-11-16" in out:
            saw_late_as_week = True
        assert len(cards) == len([k for k in held.values() if k == ["day"]])
        wake += timedelta(days=1)
    # The late week was held as days until its summary arrived, then switched.
    assert saw_late_as_days and saw_late_as_week
    # October was held as weeks until its paragraph came on Nov 8, then as it.
    assert saw_october_as_weeks and saw_october_as_paragraph


def test_a_month_with_no_paragraph_yet_stays_as_its_weeks(vault, data_dir):
    """November has no paragraph yet (it is written on Dec 8), so on Dec 30
    its days are still held, not skipped."""
    import sqlstore
    conn = sqlstore.open_db()
    _card(conn, "2026-11-02.0900b", "early november")
    _card(conn, "2026-12-29.0900b", "yesterday")
    conn.commit()
    conn.close()
    _journal_manifest(data_dir)
    out, cards = boot_context.build_package(date(2026, 12, 30))
    assert "early november" in out and "yesterday" in out
    assert [card["id"] for card in cards] == ["2026-11-02.0900b", "2026-12-29.0900b"]


def test_a_heading_loads_only_that_section_of_a_file(vault, data_dir):
    (vault / "me.md").write_text("Lead paragraph.\n\n## At a glance\n\nBorn: 1997.\n\n"
                                 "## Background\n\nA long story.\n")
    _manifest(data_dir, {"sections": [{"files": ["me.md"], "heading": "At a glance"}]})
    out = boot_context.build(date(2026, 9, 25))
    assert "Born: 1997." in out and "A long story" not in out and "Lead paragraph" not in out


def test_a_claude_md_the_boot_carries_is_not_loaded_again_by_claude_code(vault, data_dir):
    """The Keeper's manifest is in its boot package; Claude Code must be told
    not to load the same file a second time when the Keeper works in its
    folder. A file the package holds only one section of is not excluded."""
    from routes import observatory
    (vault / "CLAUDE.md").write_text("the manifest")
    (vault / "me.md").write_text("## At a glance\n\nBorn: 1997.\n")
    (vault / "sub").mkdir()
    (vault / "sub" / "CLAUDE.md").write_text("## Top\n\nonly part of it\n")
    _manifest(data_dir, {"sections": [{"files": ["CLAUDE.md"]},
                                      {"files": ["sub/CLAUDE.md"], "heading": "Top"}]})
    (data_dir / "bot_chats").mkdir(exist_ok=True)
    boot = observatory.attach_boot_package("conv-9")
    settings = observatory._session_settings(
        {"system_prompt_file": boot, "guard_docs": False, "act_gate": False}, ["Read"])
    assert settings["claudeMdExcludes"] == [str((vault / "CLAUDE.md").resolve())]
    assert "claudeMdExcludes" not in observatory._session_settings(
        {"guard_docs": False, "act_gate": False}, ["Read"])

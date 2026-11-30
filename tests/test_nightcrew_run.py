"""Tests for the overnight worker's decision logic (scripts/nightcrew_run.py).

Plain English: the worker itself spawns Claude and runs the full test suite, so
it can't be exercised end-to-end here. What IS tested is everything that
decides WHETHER and HOW — the memory guard, the skip-what's-already-waiting
rule, how an agent turn is scored into ready/failed/parked, and the branch
sweep's age cutoff, and telling a throttled turn from a declined one. Those
are the parts that can silently drift and cost her
either a wrong diagnosis on a card or a broken morning.

The safety guarantees are asserted as facts about the code (the brief forbids
git-write and systemctl; the worktree lives under /tmp) so that loosening one
has to be a deliberate edit to a test, not an accident.
"""
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import nightcrew_run as nc  # noqa: E402


# --- the memory guard -------------------------------------------------------

def test_memory_headroom_math_leaves_the_floor_intact():
    """One worker needs its own peak PLUS the floor gunicorn lives in — the
    check is `avail < FLOOR + NEED`, so a box with exactly the floor free must
    not admit anything."""
    assert nc.FLOOR_MB + nc.NEED_MB > nc.FLOOR_MB
    assert nc.NEED_MB >= 900, "an agent plus its verify step peaks near 900MB"


def test_mem_available_reads_a_real_number():
    assert nc.mem_available_mb() > 0


# --- skip what's already waiting -------------------------------------------

ABC = {"id": "abc", "tab": "today", "text": "fix the thing"}


def test_note_with_undismissed_run_is_skipped(data_dir):
    import store
    store.write("night_runs.json", {"runs": [
        {"id": "r1", "note_id": "abc", "status": "ready", "note_text": "fix the thing"},
    ]})
    assert nc.already_pending(ABC) is True


def test_note_with_dismissed_run_is_attempted_again(data_dir):
    """Once she's cleared the card, the note is fair game — otherwise a single
    failed attempt would retire a note forever."""
    import store
    store.write("night_runs.json", {"runs": [
        {"id": "r1", "note_id": "abc", "status": "failed", "dismissed": True,
         "note_text": "fix the thing"},
    ]})
    assert nc.already_pending(ABC) is False


def test_unknown_note_is_not_pending(data_dir):
    import store
    store.write("night_runs.json", {"runs": []})
    assert nc.already_pending({"id": "nope", "tab": "today", "text": "x"}) is False


def test_edited_note_is_fair_game_despite_a_pending_card(data_dir):
    """The question loop's whole re-queue signal: she answers a worker's
    questions by editing the note, so text-changed must beat card-pending —
    otherwise answering does nothing until she also finds and clears a card."""
    import store
    store.write("night_runs.json", {"runs": [
        {"id": "r1", "note_id": "abc", "status": "parked",
         "note_text": "fix the thing"},
    ]})
    amended = {"id": "abc", "tab": "today",
               "text": "fix the thing — yes, only on the selected day"}
    assert nc.already_pending(amended) is False


def test_run_without_recorded_text_still_blocks(data_dir):
    """Can't-tell defaults to the cautious side: a record predating note_text
    must not read as 'she edited it'."""
    import store
    store.write("night_runs.json", {"runs": [
        {"id": "r1", "note_id": "abc", "status": "ready"},
    ]})
    assert nc.already_pending(ABC) is True


# --- scoring one attempt ----------------------------------------------------

def _stub(monkeypatch, *, touched, green=True, last="", tail="ok", error=None):
    """Drive do_note without git, Claude, or a test run. Each collaborator is
    replaced at the module boundary the real one uses."""
    monkeypatch.setattr(nc, "make_worktree", lambda nid: (nc.Path("/tmp/x"), f"agent/{nid}"))
    monkeypatch.setattr(nc, "drop_worktree", lambda p: None)
    monkeypatch.setattr(nc, "run_agent", lambda *a: ("conv1", 1.25, last, error))
    monkeypatch.setattr(nc, "changed_files", lambda w: touched)
    monkeypatch.setattr(nc, "diff_stat", lambda w: "1 file changed, 2 insertions(+)")
    monkeypatch.setattr(nc, "verify", lambda w: (green, tail))
    monkeypatch.setattr(nc, "commit", lambda w, n: True)


NOTE = {"id": "n1", "tab": "today", "text": "Add a search for to-dos"}


def test_green_run_with_changes_is_ready(monkeypatch):
    _stub(monkeypatch, touched=["frontend/src/x.tsx"], green=True)
    run = nc.do_note(NOTE)
    assert run["status"] == "ready"
    assert run["branch"] == "agent/n1"
    assert run["cost_usd"] == 1.25


def test_red_tests_are_failed_not_ready(monkeypatch):
    """The whole point of this script running the suite: a change that breaks
    tests must never reach her as a mergeable card."""
    _stub(monkeypatch, touched=["routes/todos.py"], green=False, tail="1 failed")
    run = nc.do_note(NOTE)
    assert run["status"] == "failed"
    assert run["test_tail"] == "1 failed"


def test_no_changes_is_parked(monkeypatch):
    _stub(monkeypatch, touched=[], last="I looked but the element already exists.")
    run = nc.do_note(NOTE)
    assert run["status"] == "parked"


def test_parked_line_becomes_the_reason(monkeypatch):
    """The agent's own PARKED sentence is the most useful explanation available,
    so it's lifted onto the card verbatim rather than replaced by boilerplate."""
    _stub(monkeypatch, touched=[],
          last="Looked at it.\nPARKED: the note names a tab that doesn't exist.")
    run = nc.do_note(NOTE)
    assert run["reason"] == "the note names a tab that doesn't exist."


def test_empty_diff_is_parked_even_without_a_parked_line(monkeypatch):
    _stub(monkeypatch, touched=[], last="all done!")
    run = nc.do_note(NOTE)
    assert run["status"] == "parked"
    assert run["reason"] == "made no changes"


# --- the question loop: ask instead of guess --------------------------------

def test_questions_block_parks_with_the_questions_on_the_card(monkeypatch):
    _stub(monkeypatch, touched=[], last=(
        "I read the run form.\n"
        "QUESTIONS:\n"
        "1. Should the run land on the selected day even when notes are open?\n"
        "2. Or only when the notes field is empty?"))
    monkeypatch.setattr(nc, "annotate_note_questions", lambda n, q: None)
    run = nc.do_note(NOTE)
    assert run["status"] == "parked"
    assert "selected day" in run["question"]
    assert "edit the note to answer" in run["reason"]


def test_questions_are_written_onto_the_note_itself(monkeypatch, data_dir):
    """The questions must meet her where she edits notes — the panel card —
    not only on a morning card she might clear without acting."""
    import store
    store.write("dev_notes.json", {"tabs": {"today": [
        {"id": "n1", "text": "Add a search for to-dos", "created": "2026-05-01 09:00"},
    ]}})
    _stub(monkeypatch, touched=[], last="QUESTIONS: search titles only, or notes too?")
    nc.do_note(NOTE)
    saved = store.read("dev_notes.json", {})["tabs"]["today"][0]
    assert saved["night_questions"] == "search titles only, or notes too?"


def test_annotation_failure_does_not_lose_the_card(monkeypatch):
    """The note write is a nicety; the run record is the audit trail. A store
    hiccup must downgrade to a log line, not a crashed night."""
    def boom(note, questions):
        raise RuntimeError("store unavailable")
    _stub(monkeypatch, touched=[], last="QUESTIONS: which emoji?")
    monkeypatch.setattr(nc, "annotate_note_questions", boom)
    run = nc.do_note(NOTE)
    assert run["status"] == "parked"
    assert run["question"] == "which emoji?"


def test_parse_questions_takes_the_whole_block():
    got = nc.parse_questions(
        "Looked at the code.\nQUESTIONS:\nA?\nB?\n\nC?")
    assert got == "A?\nB?\nC?"


def test_parse_questions_accepts_the_singular_marker():
    assert nc.parse_questions("QUESTION: which tab?") == "which tab?"


def test_parse_questions_is_empty_when_the_worker_did_not_ask():
    assert nc.parse_questions("PARKED: too big to do safely.") == ""
    assert nc.parse_questions("") == ""
    assert nc.parse_questions(None) == ""


def test_last_assistant_text_reads_the_real_stream_json_shape(tmp_path):
    """Pinned against the actual event shape in bot_chats/*.jsonl — assistant
    text lives nested at message.content[].text, NOT at a top-level "text".
    The first night of the question loop (2026-08-05) lost every question the
    workers asked because the extraction read the flat field; this test is the
    regression pin, built from a real event, not a stub."""
    import json
    log = tmp_path / "conv.jsonl"
    events = [
        {"type": "user", "text": "the brief"},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "text", "text": "Reading the code first."}]}},
        {"type": "system", "subtype": "turn_start"},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t1", "name": "Read", "input": {}},
            {"type": "text", "text": "QUESTIONS:\nWhich store did you mean?"}]}},
        {"type": "result", "is_error": False},
    ]
    log.write_text("\n".join(json.dumps(e) for e in events))
    last = nc.last_assistant_text(log)
    assert last == "QUESTIONS:\nWhich store did you mean?"
    assert nc.parse_questions(last) == "Which store did you mean?"


def test_last_assistant_text_survives_a_missing_or_garbled_log(tmp_path):
    assert nc.last_assistant_text(tmp_path / "nope.jsonl") == ""
    bad = tmp_path / "bad.jsonl"
    bad.write_text("not json at all")
    assert nc.last_assistant_text(bad) == ""


def test_a_crash_still_produces_a_card(monkeypatch):
    """A night that attempts a note and produces no record is a night she can't
    audit — every path through do_note returns something."""
    def boom(nid):
        raise RuntimeError("worktree add failed")
    monkeypatch.setattr(nc, "make_worktree", boom)
    run = nc.do_note(NOTE)
    assert run["status"] == "failed"
    assert "worktree add failed" in run["reason"]


def test_worktree_is_always_dropped_even_on_failure(monkeypatch):
    dropped = []
    _stub(monkeypatch, touched=["a.py"], green=False)
    monkeypatch.setattr(nc, "drop_worktree", lambda p: dropped.append(p))
    nc.do_note(NOTE)
    assert dropped, "a failed run must not leave a worktree behind"


# --- the safety guarantees, pinned -----------------------------------------

def test_worktrees_live_under_tmp():
    assert str(nc.WORKTREE_ROOT) == "/tmp"


def test_brief_forbids_git_writes_and_services():
    """These sentences are the worker's whole safety contract. Deleting one
    should require deleting a test, not slip through a reword."""
    for forbidden in ("git commit", "git push", "git merge", "systemctl", "sudo"):
        assert forbidden in nc.BRIEF, f"brief no longer forbids {forbidden!r}"


def test_brief_tells_the_worker_not_to_claim_success():
    assert "DO NOT claim your work passes" in nc.BRIEF


def test_brief_gives_a_parked_escape_hatch():
    assert "PARKED:" in nc.BRIEF


def test_brief_tells_the_worker_to_ask_instead_of_guessing():
    """The question loop starts in the brief — if `QUESTIONS:` drops out of it,
    ambiguous notes silently go back to being guessed at."""
    assert "QUESTIONS:" in nc.BRIEF
    assert "make NO changes" in nc.BRIEF


def test_brief_names_the_worktree_so_the_worker_can_self_check():
    filled = nc.brief_for({"id": "n1", "tab": "today", "text": "x"},
                          "/tmp/nightcrew-n1", "agent/n1")
    assert "/tmp/nightcrew-n1" in filled
    assert "/opt/exocortex/skeleton" in filled  # named as forbidden


def test_max_notes_is_a_small_number():
    """This is the usage knob, and how much can ship live while she sleeps —
    it draws on the same subscription window as her day. A jump here should
    be deliberate."""
    assert 1 <= nc.MAX_NOTES <= 5


def test_pick_mode_ladder_reads_off_the_registry(data_dir):
    """The 2026-08-05 lesson: oldest-first self-queuing resurfaced notes she'd
    been ignoring on purpose. Initiative is a ladder now — absent flag, absent
    row, and any stray value all mean off; "picks" proposes without working;
    only literal true is the original full self-queue."""
    import store
    assert nc.pick_mode() == "off"
    store.write("scheduled_runs.json", {"runs": [{"id": "nightcrew", "enabled": True}]})
    assert nc.pick_mode() == "off"
    store.write("scheduled_runs.json",
                {"runs": [{"id": "nightcrew", "self_queue": "yes"}]})
    assert nc.pick_mode() == "off"
    store.write("scheduled_runs.json",
                {"runs": [{"id": "nightcrew", "self_queue": "picks"}]})
    assert nc.pick_mode() == "picks"
    store.write("scheduled_runs.json",
                {"runs": [{"id": "nightcrew", "self_queue": True}]})
    assert nc.pick_mode() == "full"


def _days_ago(days):
    """A `created` stamp inside the nominator's one-week window."""
    return (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d 09:00")


def test_picks_mode_proposes_without_touching_the_notes(data_dir):
    """A pick is a card, not work and not a moon: the note itself must be
    untouched (approval lives on the card until making turns on), and the
    record must carry the why + the note's age — the information her
    picking-policy feedback aims at."""
    import store
    store.write("dev_notes.json", {"tabs": {"today": [
        {"id": "old1", "text": "Add a search for to-dos", "created": _days_ago(3)},
        {"id": "new1", "text": "Re add edit button to habits", "created": _days_ago(1)},
    ]}})
    store.write("night_runs.json", {"runs": []})
    n = nc.record_picks(store.read("dev_notes.json", {})["tabs"])
    assert n == 2
    runs = store.read("night_runs.json", {})["runs"]
    assert [r["note_id"] for r in runs] == ["new1", "old1"], "newest first"
    assert runs[0]["status"] == "picked"
    assert "#1 of 2" in runs[0]["pick_reason"]
    assert runs[1]["note_created"] == _days_ago(3)
    notes = store.read("dev_notes.json", {})["tabs"]["today"]
    assert all("night" not in x for x in notes), "no moon was flipped"


def test_a_note_once_picked_is_never_proposed_again(data_dir):
    """Re-proposing something she already saw — judged or not — is the
    pestering failure mode. One pick card per note, ever; the nominator
    moves down the backlog instead."""
    import store
    store.write("dev_notes.json", {"tabs": {"today": [
        {"id": "old1", "text": "Add a search for to-dos", "created": _days_ago(3)},
    ]}})
    store.write("night_runs.json", {"runs": [
        {"id": "p-1", "status": "picked", "note_id": "old1"},
    ]})
    assert nc.record_picks(store.read("dev_notes.json", {})["tabs"]) == 0


def test_full_mode_self_queue_green_lights_through_judgments(data_dir):
    """When making turns on, a note the crew picks for itself must carry an
    `approved` judgment by the crew — not the retired `night` flag, which
    nothing reads any more, so the note would neither pass lock 1 nor count
    as answered and would be re-picked every night."""
    import store
    import devnote_judgments
    store.write("dev_notes.json", {"tabs": {"today": [
        {"id": "old1", "text": "Add a search for to-dos", "created": _days_ago(3)},
    ]}})
    rows = nc.self_queue(store.read("dev_notes.json", {})["tabs"], 1)
    note = store.read("dev_notes.json", {})["tabs"]["today"][0]
    assert ([r["id"] for r in rows], devnote_judgments.history(note)[-1]["by"],
            devnote_judgments.is_green_lit(note), "night" in note) == (
        ["old1"], "crew", True, False)


def test_failed_test_ids_reads_the_short_summary():
    lines = ["....", "FAILED tests/a.py::test_x - AssertionError: boom",
             "FAILED tests/b.py::test_y[1]", "1 failed, 3 passed"]
    assert nc.failed_test_ids(lines) == ["tests/a.py::test_x", "tests/b.py::test_y[1]"]


def _verify_with(monkeypatch, *, worktree_fails, main_fails):
    """verify() with every gate faked: the worktree's pytest fails
    `worktree_fails`, and a rerun on main fails `main_fails`."""
    def fake_run(cmd, cwd=None, **kw):
        if "pytest" in cmd:
            failing = main_fails if cwd == str(nc.SKELETON) else worktree_fails
            out = "\n".join(f"FAILED {t} - boom" for t in failing)
            return subprocess.CompletedProcess(cmd, 1 if failing else 0, stdout=out, stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")
    monkeypatch.setattr(nc.subprocess, "run", fake_run)
    return nc.verify(Path("/tmp/nightcrew-fake"))


def test_a_failure_main_already_has_does_not_redden_the_card(monkeypatch):
    """The 2026-08-12..16 false reds: one test broken on main failed seven
    unrelated night runs."""
    green, tail = _verify_with(monkeypatch, worktree_fails=["tests/a.py::t"],
                               main_fails=["tests/a.py::t"])
    assert (green, "also fail on main" in tail) == (True, True)


def test_a_failure_only_the_change_has_stays_red(monkeypatch):
    green, _ = _verify_with(monkeypatch, worktree_fails=["tests/a.py::t", "tests/b.py::u"],
                            main_fails=["tests/a.py::t"])
    assert green is False


def test_night_workers_are_walled_and_ungated():
    """The act-vs-ask gate raises cards nobody answers at midnight — the first
    real night had workers denied plain grep — so the conv entry carries the
    explicit act_gate:False override. What makes that safe is the wall: the
    turn's config must ask rr._spawn for it, or an ungated agent runs open."""
    import inspect
    src = inspect.getsource(nc.walled_turn)
    assert '"act_gate": False' in src
    assert '"wall": True' in src and '"wall_kind": "worker"' in src


# --- branch sweep -----------------------------------------------------------

def _record_branches(*names):
    import store
    store.write("night_runs.json",
                {"runs": [{"id": f"r{i}", "branch": n} for i, n in enumerate(names)]})


def test_sweep_deletes_only_branches_past_the_ttl(monkeypatch, data_dir):
    _record_branches("agent/old", "agent/new")
    old = (datetime.now() - timedelta(days=nc.BRANCH_TTL_DAYS + 3)).isoformat()
    new = (datetime.now() - timedelta(days=1)).isoformat()
    deleted = []

    def fake_run(cmd, **kw):
        if "for-each-ref" in cmd:
            return subprocess.CompletedProcess(
                cmd, 0, stdout=f"agent/old {old}\nagent/new {new}\n", stderr="")
        if "branch" in cmd and "-D" in cmd:
            deleted.append(cmd[-1])
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(nc.subprocess, "run", fake_run)
    nc.sweep_old_branches()
    assert deleted == ["agent/old"]


def test_sweep_leaves_a_spinoff_branch_alone(monkeypatch, data_dir):
    """Spinoff worktrees share the agent/ prefix; an old one with unmerged
    commits is her work, not the crew's leftovers."""
    _record_branches("agent/old")
    old = (datetime.now() - timedelta(days=nc.BRANCH_TTL_DAYS + 3)).isoformat()
    deleted = []

    def fake_run(cmd, **kw):
        if "for-each-ref" in cmd:
            return subprocess.CompletedProcess(
                cmd, 0, stdout=f"agent/old {old}\nagent/food-sql {old}\n", stderr="")
        if "branch" in cmd and "-D" in cmd:
            deleted.append(cmd[-1])
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(nc.subprocess, "run", fake_run)
    nc.sweep_old_branches()
    assert deleted == ["agent/old"]


def test_sweep_survives_an_unparseable_date(monkeypatch, data_dir):
    def fake_run(cmd, **kw):
        if "for-each-ref" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="agent/x notadate\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
    monkeypatch.setattr(nc.subprocess, "run", fake_run)
    nc.sweep_old_branches()  # must not raise


@pytest.mark.parametrize("status", ["ready", "failed", "parked"])
def test_every_status_the_worker_emits_is_one_the_ui_draws(status):
    """routes/nightcrew.TERMINAL and NightCrewLane's STATUS table must agree
    with what do_note can actually produce, or a card renders blank."""
    from routes.nightcrew import TERMINAL
    assert status in TERMINAL


# --- usage limits: the real ceiling, not money ------------------------------

@pytest.mark.parametrize("err", [
    "API Error: 429 Too Many Requests",
    "Claude usage limit reached",
    "rate_limit_error",
    "Overloaded",
])
def test_throttle_markers_are_recognised(err):
    assert nc.looks_throttled(err) is True


@pytest.mark.parametrize("err", [None, "", "ENOENT: no such file", "test failed"])
def test_ordinary_errors_are_not_throttling(err):
    assert nc.looks_throttled(err) is False


def test_throttled_turn_parks_the_note_rather_than_blaming_it(monkeypatch):
    """A rate-limited turn changes no files — identical on the surface to an
    agent that read the note and sensibly declined. Scoring them the same would
    tell her a note was ambiguous when she was actually just throttled."""
    _stub(monkeypatch, touched=[], error="API Error: 429 Too Many Requests")
    run = nc.do_note(NOTE)
    assert run["status"] == "parked"
    assert run["throttled"] is True
    assert "usage limit" in run["reason"]
    assert "still queued for tomorrow" in run["reason"]


def test_non_throttle_turn_error_is_a_failure_with_the_real_message(monkeypatch):
    _stub(monkeypatch, touched=[], error="spawn ENOENT")
    run = nc.do_note(NOTE)
    assert run["status"] == "failed"
    assert "spawn ENOENT" in run["reason"]


def test_a_clean_turn_is_unaffected_by_the_error_path(monkeypatch):
    _stub(monkeypatch, touched=["a.tsx"], error=None)
    assert nc.do_note(NOTE)["status"] == "ready"


def test_green_run_whose_commit_lands_nothing_is_failed(monkeypatch):
    """The stash-pop hole: if the screenshot step eats the diff, the branch is
    empty — a mergeable card with nothing behind it is the lane's one
    unforgivable lie, so a commit that lands nothing downgrades the run."""
    _stub(monkeypatch, touched=["a.tsx"], green=True)
    monkeypatch.setattr(nc, "commit", lambda w, n: False)
    run = nc.do_note(NOTE)
    assert run["status"] == "failed"
    assert "never reached the branch" in run["reason"]


def test_throttled_note_stays_queued_for_tomorrow(data_dir):
    """A throttled turn attempted nothing, and its card promises "still queued
    for tomorrow" — so the undismissed card must NOT block tomorrow's pickup
    the way a real attempt's card does. The card costs her nothing to ignore."""
    import store
    store.write("night_runs.json", {"runs": [
        {"id": "r1", "note_id": "abc", "status": "parked", "throttled": True,
         "note_text": "fix the thing"},
    ]})
    assert nc.already_pending(ABC) is False


# --- the day source ships what passes the guard ------------------------------
# Against a REAL throwaway git repo standing in for the live checkout: the
# refusals worth pinning (a dirty tree, what the branch diff touches, that the
# revert undoes exactly the merge) are git's own behaviour, not mocks of it.

import store  # noqa: E402
from routes import nightcrew as doors  # noqa: E402


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


@pytest.fixture
def live(tmp_path, monkeypatch, data_dir):
    """A tiny live checkout with an Observatory screen file and the agent
    machinery file in it, wired in as SKELETON for both the script and the
    doors. Go-live is stubbed: no npm build, no signal to a real server."""
    repo = tmp_path / "live"
    for rel in ("frontend/src/features/observatory/Composer.tsx", "routes/observatory.py", "a.txt"):
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text("one\n")
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "night@test")
    _git(repo, "config", "user.name", "night")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "seed")
    monkeypatch.setattr(nc, "SKELETON", repo)
    monkeypatch.setattr(doors, "SKELETON", repo)
    monkeypatch.setattr(doors, "_start_go_live", lambda run_id: None)
    return repo


def _ready_run(repo, rel, run_id="r1", lines=1):
    """A ready day run whose agent/ branch changes `rel` by `lines` lines."""
    branch = f"agent/{run_id}"
    _git(repo, "checkout", "-q", "-b", branch)
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_text("".join(f"line {n}\n" for n in range(lines)))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "nightcrew: change")
    _git(repo, "checkout", "-q", "main")
    run = {"id": run_id, "note_id": f"day-{run_id}", "status": "ready", "branch": branch,
           "source": "day", "note_text": "make the send button bigger"}
    with store.mutate("night_runs.json", {"runs": []}) as data:
        data.setdefault("runs", []).append(run)
    return run


def _stored(run_id):
    return next(r for r in store.read("night_runs.json", {})["runs"] if r["id"] == run_id)


def test_a_small_observatory_change_ships_and_reverts_exactly(live):
    """The Observatory's screen is hers to have changed live (2026-11-29), and
    the undo is one door that takes back exactly that change."""
    run = _ready_run(live, "frontend/src/features/observatory/Composer.tsx")
    assert nc.ship(run) is True
    stored = _stored("r1")
    assert stored["status"] == "merged" and stored["auto"] is True
    assert stored["merge_commit"] == _git(live, "rev-parse", "HEAD").stdout.strip()
    assert "line 0" in (live / "frontend/src/features/observatory/Composer.tsx").read_text()

    body, status = doors.revert_run("r1")
    assert status == 200 and body["ok"]
    assert (live / "frontend/src/features/observatory/Composer.tsx").read_text() == "one\n"
    assert _stored("r1")["status"] == "reverted"


def test_a_change_to_guarded_code_waits_for_her(live):
    run = _ready_run(live, "routes/observatory.py")
    assert nc.ship(run) is False
    stored = _stored("r1")
    assert stored["status"] == "ready" and "agent machinery" in stored["ship_held"]
    assert (live / "routes/observatory.py").read_text() == "one\n"
    # Her Merge tap still works on a held run.
    assert doors.merge_run("r1")[0]["ok"] is True


def test_a_big_change_waits_for_her(live):
    run = _ready_run(live, "a.txt", lines=nc.MAX_SHIP_LINES + 10)
    assert nc.ship(run) is False
    assert "lines" in _stored("r1")["ship_held"]


def test_a_dirty_checkout_holds_rather_than_fails(live):
    run = _ready_run(live, "a.txt")
    (live / "routes/observatory.py").write_text("her uncommitted work\n")
    assert nc.ship(run) is False
    stored = _stored("r1")
    assert stored["status"] == "ready"
    assert stored["ship_held"] == "your checkout had uncommitted changes"
    assert (live / "routes/observatory.py").read_text() == "her uncommitted work\n"


def test_a_day_night_ships_only_what_passed_and_reports_once(data_dir, monkeypatch):
    """The whole night, with the agent work stubbed: a red change is never
    shipped, the green one is, go-live runs ONCE for the night, and one push
    says what happened and opens the /night page."""
    store.write("scheduled_runs.json", {"runs": [{"id": "nightcrew", "enabled": True,
                                                  "source": "day"}]})
    monkeypatch.setattr(nc, "sweep_old_branches", lambda: None)
    monkeypatch.setattr(nc.usage_ledger, "usage_snapshot", lambda: {})
    monkeypatch.setattr(nc, "room_for_one_more", lambda: (True, "ok"))
    rows = [{"id": "day-green", "tab": "day", "text": "green"},
            {"id": "day-red", "tab": "day", "text": "red"}]
    monkeypatch.setattr(nc, "plan_tonight", lambda day: (rows, 0.5, None))
    monkeypatch.setattr(nc, "do_note", lambda note: {
        "id": f"r-{note['id']}", "note_id": note["id"], "branch": f"agent/{note['id']}",
        "status": "ready" if note["text"] == "green" else "failed", "cost_usd": 1.0})
    shipped_calls, go_live_calls, pushes = [], [], []

    def fake_ship(run):
        shipped_calls.append(run["id"])
        with store.mutate("night_runs.json", {"runs": []}) as data:
            for r in data["runs"]:
                if r["id"] == run["id"]:
                    r["status"] = "merged"
        return True
    monkeypatch.setattr(nc, "ship", fake_ship)
    monkeypatch.setattr(doors, "_go_live", lambda ids, reload_target=None: go_live_calls.append(ids))
    from routes import push
    monkeypatch.setattr(push, "_dispatch", lambda subs, title, body, suppress_presence, url:
                        pushes.append((title, body, url)) or {})

    assert nc.main() == 0
    assert shipped_calls == ["r-day-green"]
    assert go_live_calls == [["r-day-green"]]
    assert pushes == [("1 change went live last night", "1 card to read", "/night")]
    assert store.read("scheduled_runs.json", {})["runs"][0]["last_cost_usd"] == 2.5


def test_a_quiet_night_sends_no_push():
    assert nc.morning_words([]) is None


def test_a_worker_refused_by_the_wall_says_how_to_fix_it(monkeypatch):
    _stub(monkeypatch, touched=[])

    def refused(*a):
        raise nc.fairywall.NoWall("no token")
    monkeypatch.setattr(nc, "run_agent", refused)
    monkeypatch.setattr(nc.fairywall, "available", lambda: True)
    run = nc.do_note({**NOTE, "source": "day", "source_cards": ["c1"]})
    assert run["status"] == "failed" and "sandbox login token" in run["reason"]
    assert run["source_cards"] == ["c1"]

"""The ear and the sessions waiting on her (tools/ear/ear_notices.py, and its
use in tools/ear/ear.py, window.py and popup.py).

What these pin, the way it's really used: asking "any notices?" is caught
only as a whole utterance, never inside a journal thought; the read-out
names sessions by title, joins what each wants, and stops at five; a chime
plays when something new waits, then no more than every five minutes, never
over her, and never with the Read-aloud switch off; a chime she doesn't
answer is read out once she has spoken and the ear is back to listening;
what she has heard stays heard across a restart, and something new asked by
the same session is unheard again; a new notice pops the window unless Silence is on; sound only in Spark's hour,
for Coding notices, and never with Silence on; clicking
one opens its session in her browser. The ear starts quiet: the first list is heard.
"""
import time

import pytest

from test_ear import ear  # noqa: F401  (the ear fixture, with fake sounds and sender)
from tools.ear import ear as ear_tool
from tools.ear import ear_notices, modes
from tools.ear import popup as ear_popup


def _notice(conv, kind="questions", title=None, key=None, about="about it", room="coding"):
    return {"key": key or f"{conv}|{kind}|1", "conv": conv, "title": title or f"Session {conv}",
            "kind": kind, "about": about, "room": room, "url": f"/observatory/ask?conv={conv}"}


@pytest.mark.parametrize("said", [
    "Any notices?", "any notices", "Notifications.", "What's waiting?", "what is waiting for me",
    "Read my notices.", "Who needs me?", "Okay, any notifications?", "Do I have any notifications?",
    "Tell me my notices please.",
])
def test_asking_for_notices_is_heard_in_many_spellings(said):
    assert ear_notices.asks_for_notices(said)


@pytest.mark.parametrize("said", [
    "Any notices about the move came in the mail today.",
    "I wonder who needs me more, the cat or the garden.",
    "What's waiting for me at the end of this year is a lot of rest.",
    "notice how the light changes",
])
def test_a_journal_thought_that_mentions_notices_stays_a_thought(said):
    assert not ear_notices.asks_for_notices(said)


def test_the_read_out_names_sessions_by_title_joins_their_asks_and_stops_at_five():
    one = ear_notices.words([_notice("a", title="spin: ear-alerts", about="popup"),
                             _notice("a", "sudo", title="spin: ear-alerts")])
    assert one == "One session wants you. ear alerts has questions for you and needs your sudo password."
    many = ear_notices.words([_notice(str(n), title=f"Job {n}") for n in range(7)])
    assert many.startswith("Seven sessions want you. Job 0 has questions for you.")
    assert "Job 4" in many and "Job 5" not in many and many.endswith("And two more.")
    assert ear_notices.words([]) == "Nothing is waiting."


def test_the_bell_chimes_on_something_new_then_every_five_minutes_until_heard(tmp_path):
    bell = ear_notices.Bell(tmp_path / "heard.json")
    # The first list ever counts as heard: the ear starts quiet.
    assert bell.update([_notice("old")]) == [] and not bell.chime_due(0.0)
    assert bell.update([_notice("old"), _notice("a")]) == [_notice("a")]
    assert bell.chime_due(0.0)
    bell.chimed(0.0)
    assert not bell.chime_due(299.0) and bell.chime_due(300.0)
    # Unanswered, and she has spoken since: a read-out is owed.
    assert not bell.read_due()
    bell.she_spoke()
    assert bell.read_due()
    bell.mark_heard()
    assert not bell.chime_due(10_000.0) and not bell.read_due()
    # Heard survives a restart; a new set from the same session is new.
    again = ear_notices.Bell(tmp_path / "heard.json")
    assert again.update([_notice("a")]) == [] and not again.chime_due(0.0)
    fresh = _notice("a", key="a|questions|2")
    assert again.update([fresh]) == [fresh] and again.chime_due(0.0)
    # Answered on the server: gone from the list, and nothing more is owed.
    again.chimed(0.0)
    again.update([])
    assert not again.chime_due(1_000.0) and again.last_chime is None


@pytest.fixture
def spoken(ear, monkeypatch):  # noqa: F811
    said = []
    monkeypatch.setattr(ear, "speak", lambda text, **kw: said.append((text, kw.get("speaker"))))

    def wait():
        deadline = time.monotonic() + 2
        while not said and time.monotonic() < deadline:
            time.sleep(0.01)
        return said
    return wait


def test_the_ear_chimes_reads_after_she_speaks_and_answers_when_asked(ear, spoken):  # noqa: F811
    base = time.monotonic() + 5     # the ear's clock: a chime is timed on it (cue_playing)

    def waiting_chimes():
        return ear.player.cues.count("waiting")
    ear.bell.update([])             # the ear's first list, heard as it starts
    ear.mode = modes.SPARK          # notices only make a sound in Spark's hour
    ear.light.set("listening")
    ear._fresh_notices = [_notice("a", title="Lights fix", kind="sudo")]
    # Not over her: while she talks it waits.
    ear.light.set("hearing")
    ear.mind_notices(base)
    assert waiting_chimes() == 0
    ear.light._held_until = 0; ear.light.set("listening")
    ear.mind_notices(base + 1)
    assert waiting_chimes() == 1
    ear.mind_notices(base + 100)
    assert waiting_chimes() == 1, "at most every five minutes"
    # She talks (an entry, sent), then the ear is back to listening: read.
    ear.light.set("hearing")
    ear.mind_notices(base + 110)
    ear.light._held_until = 0; ear.light.set("listening")
    ear.mind_notices(base + 120)
    assert spoken() == [("One session wants you. Lights fix needs your sudo password.", "spark")]
    assert all(n["heard"] for n in ear.bell.marked())
    ear.mind_notices(base + 1000)
    assert waiting_chimes() == 1, "heard: no more chimes"


def test_notices_sound_only_in_sparks_hour_for_coding_and_never_when_silenced(ear):  # noqa: F811
    base = time.monotonic() + 5
    ear.bell.update([])
    ear.light.set("listening")
    ear._fresh_notices = [_notice("a"), _notice("b", room="personal")]
    ear.mind_notices(base)
    assert ear.player.cues.count("waiting") == 0, "journaling: a quiet card"
    ear.mode = modes.SPARK
    ear.notices_quiet_flag.touch()            # the page's Silence switch
    ear.mind_notices(base + 1)
    assert ear.player.cues.count("waiting") == 0
    ear.notices_quiet_flag.unlink()
    ear.quiet_flag.touch()                    # Read replies aloud: off
    ear.mind_notices(base + 2)
    assert ear.player.cues.count("waiting") == 0
    ear.quiet_flag.unlink()
    ear.mind_notices(base + 3)
    assert ear.player.cues.count("waiting") == 1
    # Only the Coding one counts toward a chime.
    ear.bell.mark_heard(["a|questions|1"])
    assert ear.bell.chime_due(base + 1000, ear_notices.sounds_for) is False


def test_asking_reads_them_in_any_mode_and_journals_nothing(ear, spoken):  # noqa: F811
    ear.bell.update([])
    ear.bell.update([_notice("a", title="Pond", room="personal")])
    ear.handle_utterance("Any notices?", now=0.0)
    assert spoken() == [("One session wants you. Pond has questions for you.", "spark")]
    assert ear.sender.sent == [] and not ear.draft.pending


def test_asking_with_nothing_waiting_says_so(ear, spoken):  # noqa: F811
    ear.handle_utterance("What's waiting?", now=0.0)
    assert spoken() == [("Nothing is waiting.", "spark")]


def test_clicking_a_notice_opens_its_session_in_her_browser(ear, monkeypatch):  # noqa: F811
    opened = []
    monkeypatch.setattr(ear_tool.webbrowser, "open_new", opened.append)
    notice = _notice("2026-12-30.100000")
    ear.bell.update([])
    ear.bell.update([notice])
    ear.actions.put(("open-notice", {"key": notice["key"], "url": notice["url"]}))
    ear.do_actions(0.0, ear.home / "paused")
    assert opened == ["https://exo/observatory/ask?conv=2026-12-30.100000"]
    assert ear.bell.unheard() == []
    # Only an address on her own server is ever opened.
    ear.actions.put(("open-notice", {"url": "https://elsewhere.example/"}))
    ear.do_actions(0.0, ear.home / "paused")
    assert len(opened) == 1


def test_a_new_notice_pops_the_window_unless_silenced_and_a_heard_one_does_not():
    popper = ear_popup.Popper(idle=lambda: 999.0)
    silenced = {"state": "listening", "draft": {}, "entries": [], "notices": [], "notices_quiet": True}
    assert popper.feed(silenced, now=0.0) is None
    assert popper.feed({**silenced, "notices": [_notice("z")]}, now=0.5) is None, "Silence is on"
    popper = ear_popup.Popper(idle=lambda: 999.0)
    quiet = {**silenced, "notices_quiet": False}
    assert popper.feed(quiet, now=0.0) is None
    assert popper.feed({**quiet, "notices": [{**_notice("a"), "heard": True}]}, now=1.0) is None
    assert popper.feed({**quiet, "notices": [{**_notice("a"), "heard": True}, _notice("b")]}, now=2.0) == "show"

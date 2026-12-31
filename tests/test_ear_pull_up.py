"""The ear's side of "pull up my coding sessions" (tools/ear/show.py, and its
use in tools/ear/ear.py).

What these pin, the way it's really used: her own sentences, and each showing
verb, are caught as requests; the journal thoughts that share their words
("open up about my feelings", "a session with my therapist went well") stay
thoughts. A request opens the page the server names on her own server, says
what it is, and touches neither the draft nor a mode; a server that can't be
reached is said out loud as a warning, and nothing opens. A Spark reply that
carries a page opens it.
"""
import pytest

from test_ear import ear  # noqa: F401  (the ear fixture, with fake sounds and sender)
from tools.ear import ear as ear_tool
from tools.ear import show


@pytest.mark.parametrize("said", [
    "Pull up all of my coding sessions so that I can review them all.",
    "pull up the coding session for whatever project I'm on",
    "What projects are being currently worked on?",
    "which projects are being worked on right now",
    "Bring up the ear coding mode session.",
    "Show me my sessions.",
    "Open the kitchen project.",
    "open up the threads chat",
    "Put up the terrain for Spark.",
    "Display all my sessions.",
    "Okay, can you pull up my coding sessions?",
])
def test_asking_to_see_sessions_or_projects_is_heard(said):
    assert show.asks_to_show(said)


@pytest.mark.parametrize("said", [
    "open up about my feelings",
    "Open up about my therapy session, it was hard.",
    "show me how to let go",
    "I want to pull up my socks",
    "a session with my therapist went well",
    "I had a coding session with Sam and pulled up some old projects.",
    "Show me the way, I said, and then we sat in that session of silence for a long time and I"
    " thought about all the projects I've left behind over the years and how they still weigh",
])
def test_journal_thoughts_with_those_words_stay_thoughts(said):
    assert not show.asks_to_show(said)


class ShowingSender:
    def __init__(self, answer):
        self.answer, self.asked, self.sent = answer, [], []

    def show(self, text):
        self.asked.append(text)
        return self.answer

    def send(self, payload, timeout=None, keep=True):
        self.sent.append(payload)
        return {"ok": True, "id": "x", "reply": ""}


def _ask(ear, said, now=0.0):
    """Say it, and wait for the show request, which runs off the loop."""
    ear.handle_utterance(said, now=now)
    thread = getattr(ear, "show_thread", None)
    if thread is not None:
        thread.join(5)


def _opened(monkeypatch):
    opened = []
    monkeypatch.setattr(ear_tool.webbrowser, "open_new", opened.append)
    return opened


def test_a_request_opens_the_page_says_it_and_journals_nothing(ear, monkeypatch):  # noqa: F811
    opened = _opened(monkeypatch)
    said = []
    monkeypatch.setattr(ear, "speak", lambda text, **kw: said.append((text, kw.get("warning", False))))
    ear.sender = ShowingSender({"ok": True, "what": "sessions", "url": "/observatory",
                                "say": "Opening all your sessions."})
    _ask(ear, "Pull up all of my coding sessions.")
    assert opened == ["https://exo/observatory"]
    assert said == [("Opening all your sessions.", False)]
    assert ear.sender.sent == [] and not ear.draft.pending
    # After "hey exo" it is the same request, without the wake words.
    _ask(ear, "Hey exo, show me my sessions.", now=1.0)
    assert ear.sender.asked[-1] == "show me my sessions."
    assert ear.sender.sent == []


def test_a_page_off_her_server_is_never_opened(ear, monkeypatch):  # noqa: F811
    opened = _opened(monkeypatch)
    monkeypatch.setattr(ear, "speak", lambda text, **kw: None)
    ear.sender = ShowingSender({"ok": True, "url": "https://elsewhere.example/", "say": "Here."})
    _ask(ear, "Pull up my sessions.")
    assert opened == []


def test_no_server_is_said_as_a_warning_and_opens_nothing(ear, monkeypatch):  # noqa: F811
    opened = _opened(monkeypatch)
    said = []
    monkeypatch.setattr(ear, "speak", lambda text, **kw: said.append((text, kw.get("warning", False))))
    ear.sender = ShowingSender(None)
    _ask(ear, "What projects are being worked on?")
    assert opened == []
    assert said == [("I can't reach the exocortex to find that.", True)]


def test_a_spark_reply_that_carries_a_page_opens_it(ear, monkeypatch):  # noqa: F811
    opened = _opened(monkeypatch)
    monkeypatch.setattr(ear, "speak", lambda text, **kw: None)

    class Answering(ShowingSender):
        def poll_reply(self, pending, device):
            return {"done": True, "reply": "Here it is.",
                    "show": {"url": "/observatory/ask?conv=2026-12-30.154758", "say": "Opening it."}}
    ear.sender = Answering(None)
    ear.await_reply({"conv": "spark-conv", "offset": 0, "mail": 1, "kind": "spark"},
                     sleep=lambda seconds: None, speaker="spark")
    assert opened == ["https://exo/observatory/ask?conv=2026-12-30.154758"]


# ---- where a page opens: the Exocortex app first, the browser last ----------

def test_a_running_exocortex_app_takes_the_page_and_no_browser_opens(ear, monkeypatch, tmp_path):  # noqa: F811
    from test_desktop import FakeWindow, _free_port
    from tools.ear import desktop
    opened = _opened(monkeypatch)
    window, port = FakeWindow(), _free_port()
    ear.args.app_port = port
    door = desktop.open_door(desktop.Desktop("https://exo", window), desktop.home_dir(), port)
    try:
        assert ear.open_on_screen("/observatory")
    finally:
        door.shutdown()
        door.server_close()
    assert window.loaded == ["https://exo/observatory"] and opened == []


def test_an_installed_app_that_isnt_running_is_started_with_the_page(ear, monkeypatch, tmp_path):  # noqa: F811
    from tools.ear import desktop
    opened = _opened(monkeypatch)
    started = []
    ear.args.app_port = 1          # nothing answers there
    monkeypatch.setattr(ear_tool, "_installed_desktop_app", lambda: tmp_path / "Exocortex.app")
    monkeypatch.setattr(ear_tool.subprocess, "Popen", lambda command, **kw: started.append(command))
    assert ear.open_on_screen("/threads")
    assert started == [["open", "-a", str(tmp_path / "Exocortex.app")]]
    assert (desktop.home_dir() / "next").read_text() == "/threads" and opened == []


def test_with_no_app_the_browser_opens_and_the_log_says_why(ear, monkeypatch, capsys):  # noqa: F811
    opened = _opened(monkeypatch)
    ear.args.app_port = 1
    assert ear.open_on_screen("/threads")
    assert opened == ["https://exo/threads"]
    assert "the Exocortex app isn't installed; opening in the browser" in capsys.readouterr().out

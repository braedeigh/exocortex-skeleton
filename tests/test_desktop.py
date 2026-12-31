"""The Exocortex desktop app (tools/ear/desktop.py): its door, the page the ear
leaves for it, one copy only, and how it is installed.

What these pin, the way it's really used, with the door driven over real HTTP
on this machine and a stand-in for the window: a page on her own server is
loaded into the one window, and anything else — another site, a wrong key —
is refused; the server's address comes only from how the app was started; a
page left in `next` is opened once and then gone; a second start hands over
to the running copy and makes no window; the window keeps its cookies
(private mode off), which is what keeps her signed in; and the Linux entry
and the Mac app say what the app grid and the Dock need.
"""
import json
import plistlib
import socket
import threading
import urllib.error
import urllib.request

import pytest

from tools.ear import desktop
from tools.ear import ear as ear_tool


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("EXO_DESKTOP_HOME", str(tmp_path))
    return tmp_path


def _free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class FakeWindow:
    def __init__(self):
        self.loaded, self.shown = [], 0
        self.native = None

    def load_url(self, url):
        self.loaded.append(url)

    def restore(self):
        pass

    def show(self):
        self.shown += 1


@pytest.fixture
def running(home):
    """A running app: its door open on a free port, a stand-in window behind it."""
    window = FakeWindow()
    app = desktop.Desktop("https://exo.example/", window)
    port = _free_port()
    door = desktop.open_door(app, home, port)
    yield window, port
    door.shutdown()
    door.server_close()


def _post(port, what, body, key):
    request = urllib.request.Request(f"http://127.0.0.1:{port}/{what}?k={key}", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            return response.status
    except urllib.error.HTTPError as refused:
        return refused.code


def test_the_door_opens_pages_on_her_server_only_and_wants_the_key(home, running):
    window, port = running
    key = (home / "key").read_text()
    assert oct((home / "key").stat().st_mode & 0o777) == "0o600"
    assert _post(port, "open", {"path": "/observatory", "url": "https://elsewhere.example"}, key) == 200
    assert window.loaded == ["https://exo.example/observatory"], "the address is the app's, not the sender's"
    assert window.shown == 1, "and it comes forward"
    for not_a_page in ("https://elsewhere.example/", "observatory", "", None, "/x\nHost: y"):
        assert _post(port, "open", {"path": not_a_page}, key) == 400
    assert _post(port, "open", {"path": "/observatory"}, "wrong") == 403
    assert _post(port, "focus", {}, key) == 200 and window.shown == 2
    assert window.loaded == ["https://exo.example/observatory"]


class FakeWebview:
    """pywebview, recording what the app asked of it."""
    def __init__(self):
        self.made, self.started = [], []

    def create_window(self, title, url, **options):
        self.made.append((title, url))
        window = FakeWindow()
        window.events = type("Events", (), {"before_show": _Hooks()})()
        return window

    def start(self, func=None, **options):
        self.started.append(options)


class _Hooks(list):
    def __iadd__(self, hook):
        self.append(hook)
        return self


def test_a_first_start_keeps_cookies_and_opens_the_page_the_ear_left(home):
    assert desktop.write_pending("/observatory/ask?conv=1", home)
    assert not desktop.write_pending("https://elsewhere.example/", home)
    webview = FakeWebview()
    assert desktop.main(["--url", "https://exo.example", "--port", str(_free_port())], webview=webview) == 0
    assert webview.made == [("Exocortex", "https://exo.example/observatory/ask?conv=1")]
    assert webview.started[0]["private_mode"] is False, "private mode wipes the login"
    assert not (home / "next").exists(), "used once"
    webview = FakeWebview()
    desktop.main(["--url", "https://exo.example", "--port", str(_free_port())], webview=webview)
    assert webview.made == [("Exocortex", "https://exo.example/")]


def test_a_second_start_hands_over_to_the_running_copy_and_makes_no_window(home, running):
    window, port = running
    webview = FakeWebview()
    assert desktop.main(["--url", "https://exo.example", "--port", str(port)], webview=webview) == 0
    assert webview.made == [] and window.shown == 1
    desktop.write_pending("/threads", home)
    assert desktop.main(["--url", "https://exo.example", "--port", str(port)], webview=webview) == 0
    assert webview.made == [] and window.loaded == ["https://exo.example/threads"]
    assert not (home / "next").exists()


def test_the_linux_entry_names_the_app_and_a_bare_reinstall_keeps_its_address(home):
    entry = desktop.desktop_entry("/v/bin/python3", "/r/desktop.py", "/h/exocortex.png")
    lines = set(entry.splitlines())
    assert {"[Desktop Entry]", "Name=Exocortex", "Exec=/v/bin/python3 /r/desktop.py",
            "Icon=/h/exocortex.png", f"StartupWMClass={desktop.LINUX_NAME}", "Type=Application"} <= lines
    (home / "settings.json").write_text(json.dumps({"url": "https://exo.example"}))
    args = type("Args", (), {"url": ""})()
    assert desktop.server_url_from(args, home) == "https://exo.example"


def test_the_mac_app_has_its_own_name_bundle_and_dock_icon_and_runs_desktop_py():
    from tools.ear import mac_window
    info = ear_tool.desktop_app_info("exocortex")
    assert info["CFBundleIdentifier"] == "org.exocortex.app", "not the ear's: its own store of cookies"
    assert info["CFBundleName"] == "Exocortex" and "LSUIElement" not in info
    assert info[mac_window.HOLDS_WINDOW] and info["CFBundleIconFile"]
    plistlib.dumps(info)
    script = ear_tool.desktop_launcher("/A/Exocortex.app/Contents/MacOS/exocortex", "/r/desktop.py",
                                       "https://exo.example", "/h/desktop.log")
    assert "exec /A/Exocortex.app/Contents/MacOS/exocortex /r/desktop.py --url https://exo.example" in script
    assert ">> /h/desktop.log 2>&1" in script
